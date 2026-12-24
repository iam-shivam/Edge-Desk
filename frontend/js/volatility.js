'use strict'
// Shared by live refresh and saved reports. The dashboard owns the change event.
let selectedVolStock = ''
function setVolStock(symbol) {
  selectedVolStock = symbol
}

function volatilityView() {
  const q = D.quant
  const stocks = q?.vol_models || {}
  const symbols = Object.keys(stocks)
  const source = D.source === 'demo' ? 'Demo · fictional prices' : 'Yahoo Finance · adjusted daily closes'
  if (!symbols.length) {
    const reasons = (q?.errors || []).filter(message => message.startsWith('Volatility research'))
    const message = !q ? 'Waiting for the daily research snapshot.' :
      'Volatility research requires 316 aligned daily closes without gaps. Check the daily feed in Connections.'
    return box('Volatility forecasts', '<small>' + source + '</small>' + (reasons.length ? lines(reasons) : notice(message)))
  }

  const symbol = symbols.includes(selectedVolStock) ? selectedVolStock : symbols.find(s => stocks[s].models) || symbols[0]
  const study = stocks[symbol]
  const options = symbols.map(s => `<option value="${esc(s)}" ${s === symbol ? 'selected' : ''}>${esc(s)}</option>`).join('')
  const header = `<div class="q-controls"><div class="row">
    <div class="actions"><label for="vol-stock">Stock</label><select id="vol-stock">${options}</select></div>
    <small>${source} · through ${dt(q.end)}</small>
  </div></div>`
  if (!study.models) return header + notice(esc(study.error || 'No model estimates for this stock.'))

  const models = study.models
  const colors = {'Historical 20':'#efbe72', 'EWMA':'#83b6ff', 'GARCH(1,1)':'#62e5c7'}
  const forecast = arr(models)
  const label = name => `<span style="color:${colors[name]}">●</span> ${esc(name)}`
  const rms = Math.sqrt(study.realized.reduce((sum,x) => sum + x*x, 0) / study.test)
  const cards = tiles([
    ...forecast.map(([name,m]) => tile(label(name), qPct(m.next), 'Next session · annualized')),
    tile('Holdout RMS', qPct(rms), `${study.test} past sessions · annualized`)
  ])

  const chart = qPlot({
    series: [
      {data:study.realized, color:'#8592a5', thin:true},
      ...forecast.map(([name,m]) => ({data:m.series, color:colors[name]}))
    ],
    labels: [study.test_start, study.test_end],
    title: symbol + ' daily volatility estimates vs absolute log returns, annualized percent'
  })
  const legend = forecast.map(([name]) => label(name)).join(' &nbsp; ') +
    ' &nbsp; <span style="color:#a8b4c6">● Absolute return</span>'
  const panel = box('One-session forecasts · annualized %',
    `<small>${legend}</small>${chart}<small>The grey line shows each session’s absolute log return scaled to a year. It is a noisy proxy for volatility.</small>`)
  const ranked = [...forecast].sort(([,a],[,b]) => a.qlike - b.qlike)
  const scores = table(['Model', 'QLIKE'], ranked.map(([name,m]) => [label(name), n(m.qlike, 5)]))
  const ranking = box('Holdout scores', scores + `<p>Lower QLIKE means smaller forecast loss on the same stock and dates. Scores can be negative.</p>
    <small>Every forecast uses only earlier closes. The next session has no observed return yet and is excluded from scoring.</small>`)

  const g = models['GARCH(1,1)'].params
  const fit = table(['Shock weight α', 'Variance weight β', 'Persistence α + β', 'Daily intercept ω'],
    [[n(g.alpha, 5), n(g.beta, 5), n(g.persistence, 5), esc(g.omega.toExponential(4))]])
  const detail = box('GARCH(1,1) fit · ' + study.train + ' training returns',
    fit + `<p>GARCH fixes its coefficients before evaluation and updates daily variance after each close. The intercept uses squared decimal returns. Persistence below 1 allows shocks to fade.</p>
    <small>All models assume zero-mean log returns and 252 sessions a year. Historical 20 uses the last 20 returns’ root mean square. EWMA uses a decay factor of ${n(models.EWMA.params.decay)}. QLIKE averages log(h) + r²/h for daily forecast variance h and observed log return r.</small>`)
  return `<div class="quant">${header}${qRange(study)}${cards}<div class="cols">${panel}${ranking}</div>${detail}</div>`
}
