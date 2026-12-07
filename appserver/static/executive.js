/* Executive Overview. Each panel loads on its own. */
var Executive = (function () {
  var esc = Health.esc;
  var $ = function (id) { return document.getElementById(id); };
  var links = {
    'Hosts & instances': 'host_heartbeat',
    'Data flow': 'data_topology',
    'HEC tokens': 'hec_performance',
    'SC4S & Edge': 'sc4s_edge'
  };
  // One status word, one colour, one shape. N/A means no signal, which never changes the estate colour.
  var STATUS = {
    RED: { kind: 'down', tone: 'bad', label: 'Needs attention', rank: 1 },
    YELLOW: { kind: 'late', tone: 'warn', label: 'Watch', rank: 2 },
    GREEN: { kind: 'ok', tone: 'ok', label: 'Healthy', rank: 3 }
  };
  var NO_SIGNAL = { kind: 'off', tone: '', label: 'No signal', rank: 4 };
  var model = { gb: '…', variance: '…', events: '…' };

  function statusOf(row) { return STATUS[row.status] || NO_SIGNAL; }

  function worstStatus(rows) {
    return rows.reduce(function (acc, row) {
      if (row.status === 'RED') return 'RED';
      if (acc === 'RED') return acc;
      if (row.status === 'YELLOW') return 'YELLOW';
      return acc;
    }, rows.length ? 'GREEN' : 'N/A');
  }

  function paintStats() {
    Health.stats($('stats'), [
      { val: model.gb, lbl: 'GB indexed, last full day' },
      { val: model.variance, lbl: 'Vs 7-day average' },
      { val: model.events, lbl: 'Events indexed, last 15 min' }
    ]);
  }

  function paintVerdict(rows) {
    var node = $('verdict');
    if (!rows.length) {
      node.innerHTML = '<div class="verdict"><p><b>No signal yet.</b></p><p>The area roll-up returned no rows. It fills a few minutes after the cache searches first run.</p></div>';
      return;
    }
    var worst = worstStatus(rows);
    var red = rows.filter(function (row) { return row.status === 'RED'; }).length;
    var yellow = rows.filter(function (row) { return row.status === 'YELLOW'; }).length;
    var trouble = rows.filter(function (row) { return row.status === 'RED' || row.status === 'YELLOW'; });
    var head = !trouble.length
      ? 'Healthy. All ' + rows.length + ' areas with a signal are green.'
      : (red ? red + ' of ' + rows.length + ' areas need attention' : '') + (red && yellow ? ', ' : '')
        + (yellow ? (red ? yellow + ' to watch' : yellow + ' of ' + rows.length + ' areas to watch') : '') + '.';
    var body = trouble.map(function (row) {
      return '<p><b>' + esc(row.area) + ': ' + esc((STATUS[row.status] || NO_SIGNAL).label) + '.</b> ' + esc(row.detail || '') + '</p>';
    }).join('');
    node.innerHTML = '<div class="verdict ' + (STATUS[worst] || NO_SIGNAL).tone + '" role="status"><p><b>' + esc(head) + '</b></p>'
      + (body || '<p>Nothing needs a person right now. The areas below show the detail.</p>') + '</div>';
  }

  function paintBar(rows) {
    var tally = { down: 0, late: 0, ok: 0, off: 0 };
    rows.forEach(function (row) { tally[statusOf(row).kind] += 1; });
    Health.stack($('areaBar'), [
      { kind: 'down', n: tally.down, label: 'Need attention' },
      { kind: 'late', n: tally.late, label: 'Watch' },
      { kind: 'ok', n: tally.ok, label: 'Healthy' },
      { kind: 'off', n: tally.off, label: 'No signal' }
    ], null, 'Areas by status');
  }

  function paintAreas(rows, findings) {
    var sorted = rows.slice().sort(function (a, b) { return statusOf(a).rank - statusOf(b).rank; });
    var html = sorted.map(function (row) {
      var st = statusOf(row);
      var view = links[row.area] || 'executive_overview';
      return '<a class="areatile ' + st.kind + '" href="' + esc(Health.page(view)) + '">' + Health.chip(st.kind, st.label)
        + '<h3>' + esc(row.area) + '</h3><p class="why">' + esc(row.detail || 'No detail reported.') + '</p><span class="go">Open ' + esc(row.area) + ' →</span></a>';
    }).join('');
    var open = findings === undefined || findings === null ? null : Health.num(findings);
    var agentKind = open === null ? 'off' : open > 0 ? 'low' : 'ok';
    var agentLabel = open === null ? 'Counting' : open > 0 ? open + ' open' : 'Clear';
    var agentText = findings === undefined
      ? 'Counting open findings.'
      : findings === null
        ? 'The finding count did not return. The work queue is still available.'
        : open + ' open finding' + (open === 1 ? '' : 's') + '. These come from the same signals as the areas, so they do not change the estate colour.';
    html += '<a class="areatile ' + agentKind + '" href="' + esc(Health.page('data_quality_agent')) + '">' + Health.chip(agentKind, agentLabel)
      + '<h3>Data Quality Agent</h3><p class="why">' + esc(agentText) + '</p><span class="go">Open the work queue →</span></a>';
    $('areaGrid').innerHTML = html;
  }

  function paintSeason(rows) {
    if (!rows.length) { $('indexSeason').innerHTML = '<p class="note">Nothing to show.</p>'; $('seasonBar').innerHTML = ''; return; }
    var below = rows.filter(function (r) { return r.season_state === 'BELOW'; }).length;
    var learning = rows.filter(function (r) { return r.season_state === 'LEARNING'; }).length;
    Health.stack($('seasonBar'), [
      { kind: 'low', n: below, label: 'Below usual' },
      { kind: 'off', n: learning, label: 'Still learning' },
      { kind: 'ok', n: rows.length - below - learning, label: 'Normal' }
    ], null, 'Indexes by how this hour compares with usual');
    $('seasonFold').open = below > 0;
    $('seasonFold').querySelector('summary').textContent = below
      ? 'Show the ' + below + ' below usual, and every other index'
      : 'Show every index';
    Health.table($('indexSeason'), rows, [
      { key: 'index', label: 'Index' }, { key: 'hour', label: 'Hour' },
      { key: 'events', label: 'Events' }, { key: 'typical', label: 'Usual for this hour' },
      { key: 'lower', label: 'Low line' }, { key: 'samples', label: 'Days' },
      { key: 'season_state', label: 'This hour' }
    ]);
  }

  function paintEmpty(rows) {
    var el = $('emptyHours');
    if (!rows.length) {
      el.innerHTML = '<p class="note">No active feeds yet. In the feed list, set a row state to active and name the index.</p>';
      return;
    }
    var html = '<div class="table-wrap"><table><thead><tr><th>Index</th><th>Empty hours</th><th>Share of the week</th><th>Last empty hour</th></tr></thead><tbody>';
    rows.forEach(function (row) {
      var pct = Math.max(0, Math.min(100, Health.num(row.empty_pct)));
      var tone = pct >= 25 ? ' bad' : '';
      html += '<tr><td>' + esc(row.index) + '</td><td>' + esc(row.empty_hours) + ' of ' + esc(row.hours) + '</td>'
        + '<td><div class="meter-cell"><div class="meter' + tone + '" role="img" aria-label="' + esc(pct + ' percent empty') + '"><i style="width:' + pct + '%"></i></div><span>' + esc(row.empty_pct) + '%</span></div></td>'
        + '<td>' + esc(row.last_empty || 'none') + '</td></tr>';
    });
    el.innerHTML = html + '</tbody></table></div>';
  }

  function start() {
    Health.link('queue', 'data_quality_agent');
    paintStats();
    var areas = [];
    var findings;
    Health.query('areas').then(function (rows) {
      areas = rows || [];
      paintVerdict(areas);
      paintBar(areas);
      paintAreas(areas, findings);
    }, function (error) {
      Health.fail($('verdict'), error);
      Health.fail($('areaGrid'), error);
    });
    Health.query('license_daily').then(function (rows) {
      var today = rows.length ? rows[rows.length - 1] : {};
      var gb = today.daily_GB, variance = today.variance_pct;
      model.gb = gb === undefined || gb === null || gb === '' ? '0' : String(gb);
      model.variance = (variance === undefined || variance === null || variance === '' ? '0' : String(variance)) + '%';
      paintStats();
      Charts.line($('ingest'), rows, '_time', ['daily_GB', 'ma_7d'], { daily_GB: 'GB that day', ma_7d: '7-day average' });
    }, function (error) { Health.fail($('ingest'), error); });
    Health.query('live').then(function (rows) {
      model.events = String((rows[0] || {}).events || '0');
      paintStats();
    }, function () { model.events = 'N/A'; paintStats(); });
    Health.query('agent_counts').then(function (rows) {
      findings = String((rows[0] || {}).open_findings || '0');
      if (areas.length) paintAreas(areas, findings);
    }, function () {
      findings = null;
      if (areas.length) paintAreas(areas, findings);
    });
    Health.query('top_indexes').then(function (rows) {
      Charts.pie($('pie'), rows, 'index', 'GB');
    }, function (error) { Health.fail($('pie'), error); });
    Health.query('index_season').then(paintSeason, function (error) { Health.fail($('indexSeason'), error); });
    Health.query('empty_hours').then(paintEmpty, function (error) { Health.fail($('emptyHours'), error); });
  }

  return { start: start, worstStatus: worstStatus };
})();
Executive.start();
