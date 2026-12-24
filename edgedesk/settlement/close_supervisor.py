"""Run the daily paper audit without opening interactive account sessions."""
import asyncio
from collections import deque
import logging

from edgedesk.settlement.daily_close import DailyClose
from edgedesk.settlement.posttrade_store import PostTradeStore
from edgedesk.market.research import IST
from edgedesk.accounts.tenant_directory import HOME


log = logging.getLogger(__name__)


class CloseSupervisor:
    """One per server. SQL owns the schedule and leases, never this status cache."""

    def __init__(self, home, clock, directory=None, startup=None, *, interval=60, parallel=2):
        self.home, self.clock, self.directory = home, clock, directory
        self.interval, self.parallel = interval, parallel
        self.startup = startup or asyncio.Lock()
        self._gates = {}
        self._scan = asyncio.Lock()
        self._wake = asyncio.Event()
        self._closing = False
        self._task = None
        self._live = {HOME: home}
        self._pending_actions = set()
        self._reports = {}
        self._last_scan = None
        self._healthy = True

    def gate(self, org):
        # Suspension takes the same lock as admission and execution for this org.
        return self._gates.setdefault(org, asyncio.Lock())

    def attach(self, target, service):
        self._live[target] = service

    def detach(self, target):
        self._live.pop(target, None)

    def changed(self, org, account, enabled):
        for target in list(self._reports):
            if target[0] == org and account in (None, target[1]):
                self._reports[target] = self._status(target, "pending" if enabled else "suspended")
        self.wake()

    def _time(self):
        return self.clock().astimezone(IST).isoformat(timespec="seconds")

    def _status(self, target, status, *, enabled=False, date=None):
        return dict(org=target[0], account=target[1], status=status, enabled=enabled,
                    date=date, checked_at=self._time())

    def describe(self, include_accounts=False):
        state = dict(running=bool(self._task and not self._task.done() and not self._closing),
                     interval_seconds=self.interval, last_scan=self._last_scan, healthy=self._healthy)
        accounts = [self._reports[k].copy() for k in sorted(self._reports)] if include_accounts else []
        return dict(supervisor=state, accounts=accounts)

    def record(self, target, report):
        # No balances, discrepancy counts, names, notes or per-user data cross books.
        if "_pending_actions" in report:
            if report["_pending_actions"]:
                self._pending_actions.add(target)
            else:
                self._pending_actions.discard(target)
        last = report["jobs"][0] if report["jobs"] else {}
        enabled = report["enabled"]
        status = last.get("status", "waiting") if enabled else "disabled"
        self._reports[target] = self._status(target, status, enabled=enabled, date=last.get("date"))

    @staticmethod
    def _visit(service):
        servicing = getattr(service, "servicing", None)
        if servicing:
            servicing.run_due()
        service.run_once()
        return dict(service.overview(), _pending_actions=bool(servicing and servicing.pending()))

    def _cold_store(self, book):
        book.start()
        settlement = PostTradeStore(book.engine, book.source)
        settlement.start()
        service = DailyClose(book, settlement)
        service.start()
        if getattr(self.home, "servicing", None):
            import secrets
            from edgedesk.accounts.identity_store import IdentityStore
            from edgedesk.settlement.servicing_store import ServicingStore
            # Cold accounts have no HTTP sessions. Recheck the actual maker
            # and checker inside the tenant's identity realm before payment.
            servicing = ServicingStore(book, settlement)
            servicing.start()
            if servicing.pending():
                identity = IdentityStore(book.engine, book.source, secrets.token_bytes(48))
                identity.start()
                servicing.identity = identity
                service.servicing = servicing
        return service

    async def _inspect(self, target):
        # Only open the SQL stores for a sleeping book, never the dashboard,
        # feed clients, credentials, sockets, or its other background workers.
        async with self.gate(target[0]):
            if self._closing:
                return
            slot = None
            if target != HOME:
                slot = await asyncio.to_thread(self.directory.lookup, *target)
                if not slot:
                    self._reports[target] = self._status(target, "suspended")
                    return
            service = self._live.get(target)
            if service is not None:
                self.record(target, await asyncio.to_thread(self._visit, service))
                return
            if target not in self._pending_actions and self._reports.get(target, {}).get("status") == "disabled":
                # A local policy change requires a live session, and will wake us.
                return
            book = await asyncio.to_thread(self.directory.open_book, slot)
            try:
                # Alembic's migration environment is shared with interactive startup.
                async with self.startup:
                    service = await asyncio.to_thread(self._cold_store, book)
                self.record(target, await asyncio.to_thread(self._visit, service))
            finally:
                await asyncio.to_thread(book.engine.dispose)

    async def scan(self):
        """Round-robin by organization with at most one active book per org."""
        async with self._scan:
            accounts = (await asyncio.to_thread(self.directory.close_accounts)
                        if self.directory else {HOME: True})
            groups = {}
            for target, active in accounts.items():
                if not active:
                    self._reports[target] = self._status(target, "suspended")
                    continue
                groups.setdefault(target[0], deque()).append(target)
            ready = deque(groups.values())

            async def visit(group):
                target = group.popleft()
                try:
                    await self._inspect(target)
                except Exception:
                    # Driver exceptions can contain credentials or local paths.
                    log.warning("Daily close could not inspect a paper account. Will retry.")
                    self._reports[target] = self._status(target, "unavailable")
                if group:
                    ready.append(group)

            while ready and not self._closing:
                batch = [ready.popleft() for _ in range(min(self.parallel, len(ready)))]
                await asyncio.gather(*(visit(group) for group in batch))
            self._last_scan = self._time()
            self._healthy = True

    async def _run(self):
        while not self._closing:
            self._wake.clear()
            try:
                await self.scan()
            except Exception:
                self._healthy = False
                log.warning("Daily close directory check deferred. Check local storage.")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.interval)
            except asyncio.TimeoutError:
                pass

    def wake(self):
        self._wake.set()

    def start(self):
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="paper-daily-close")

    async def stop(self):
        self._closing = True
        self.wake()
        if self._task:
            await self._task
