"""Launch edgedesk.web.paper_api from the project root."""
from edgedesk.web.paper_api import create_app, main, PaperStore, database_engine, IST


if __name__ == "__main__":
    raise SystemExit(main())
