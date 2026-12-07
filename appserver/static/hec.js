/* HEC Token Performance. Each panel loads on its own, so one slow search does not blank the page.
   Token state comes from the same search as the "HEC token silence" alert. Nothing here shows a token secret. */
(function () {
  var esc = Health.esc;
  var $ = function (id) { return document.getElementById(id); };
  Health.link('home', 'executive_overview');

  var LEVELS = {
    ALERT: { kind: 'down', label: 'Silent', rank: 1 },
    YELLOW: { kind: 'late', label: 'Quiet', rank: 2 },
    OK: { kind: 'ok', label: 'Sending', rank: 3 }
  };
  function levelOf(row) { return LEVELS[row.hec_state] || LEVELS.OK; }

  function seriesKeys(rows, limit) {
    return Object.keys(rows[0] || {}).filter(function (key) {
      return key !== '_time' && key !== '_span' && key.charAt(0) !== '_';
    }).slice(0, limit);
  }

  function rate(value) {
    var n = Health.num(value);
    return n >= 10 ? n.toFixed(0) : n.toFixed(1).replace(/\.0$/, '');
  }

  function meaning(row) {
    var usual = rate(row.baseline_eps), mins = Health.num(row.silent_minutes);
    if (row.hec_state === 'ALERT') {
      return 'Usually sends about ' + usual + ' events a second, and has sent nothing for ' + mins + ' minute' + (mins === 1 ? '' : 's')
        + '. Check that the sender is running, the network path is open, and the token is still enabled.';
    }
    if (row.hec_state === 'YELLOW') {
      return 'Usually sends about ' + usual + ' events a second, and has sent nothing for ' + mins + ' minute' + (mins === 1 ? '' : 's')
        + '. This is below the alert rate, so it may be normal. Check it if the sender should be busy.';
    }
    return 'Sending about ' + rate(row.recent_eps) + ' events a second.';
  }

  function paintTokens(rows, handler, totals) {
    var counts = { ALERT: 0, YELLOW: 0, OK: 0 };
    rows.forEach(function (row) { counts[LEVELS[row.hec_state] ? row.hec_state : 'OK'] += 1; });
    var rejected = handler.reduce(function (sum, row) { return sum + Health.num(row.errors); }, 0);
    var kind = counts.ALERT ? 'bad' : (counts.YELLOW || rejected ? 'warn' : 'ok');
    var parts = [];
    if (counts.ALERT) parts.push(counts.ALERT + ' silent');
    if (counts.YELLOW) parts.push(counts.YELLOW + ' quiet');
    var head;
    if (!rows.length) head = 'No HEC token activity in the last 2 hours.';
    else if (!counts.ALERT && !counts.YELLOW) head = 'All ' + rows.length + ' tokens are sending.';
    else head = (counts.ALERT + counts.YELLOW) + ' of ' + rows.length + ' tokens have stopped sending: ' + parts.join(', ') + '.';
    var sub = rejected
      ? rejected + ' request' + (rejected === 1 ? ' was' : 's were') + ' rejected or warned about in the last 4 hours. See "What is being rejected?" below.'
      : (rows.length ? 'No requests were rejected in the last 4 hours.' : 'If you expect tokens here, check that HEC is enabled and that _introspection is searchable.');
    $('verdict').innerHTML = '<div class="verdict ' + (rows.length ? kind : '') + '" role="status"><p><b>' + esc(head) + '</b></p><p>' + esc(sub) + '</p></div>';

    Health.stack($('tokenBar'), [
      { kind: 'down', n: counts.ALERT, label: 'Silent' },
      { kind: 'late', n: counts.YELLOW, label: 'Quiet' },
      { kind: 'ok', n: counts.OK, label: 'Sending' }
    ], null, 'Tokens by state');

    var t = totals || {};
    Health.stats($('stats'), [
      { val: t.tokens || rows.length, lbl: 'Tokens, last 4 hours' },
      { val: t.events || '0', lbl: 'Events, last 4 hours' },
      { val: t.gb || '0', lbl: 'GB, last 4 hours' },
      { val: rejected, lbl: 'Rejected requests', kind: rejected ? 'warn' : 'ok' }
    ]);

    var el = $('state');
    if (!rows.length) { el.innerHTML = '<p class="note">No tokens wrote metrics in the last 2 hours.</p>'; return; }
    var sorted = rows.slice().sort(function (a, b) { return levelOf(a).rank - levelOf(b).rank; });
    var html = '<div class="table-wrap"><table class="hostboard"><thead><tr><th>Status</th><th>Token</th><th>Owner</th><th>Now (events/s)</th><th>Usual (events/s)</th><th>What it means</th></tr></thead><tbody>';
    sorted.forEach(function (row) {
      var lv = levelOf(row);
      html += '<tr class="lv-' + lv.kind + '"><td>' + Health.chip(lv.kind, lv.label) + '</td>'
        + '<td><b>' + esc(row.token_label || row.token) + '</b></td><td>' + esc(row.owner) + '</td>'
        + '<td>' + esc(rate(row.recent_eps)) + '</td><td>' + esc(rate(row.baseline_eps)) + '</td>'
        + '<td class="means">' + esc(meaning(row)) + '</td></tr>';
    });
    el.innerHTML = html + '</tbody></table></div>';
  }

  var loaded = { state: null, handler: null, totals: null };
  function maybePaint() {
    if (loaded.state && loaded.handler && loaded.totals) paintTokens(loaded.state, loaded.handler, loaded.totals);
  }
  function once(name, rows) { loaded[name] = rows; maybePaint(); }
  function bothFail(error) { Health.fail($('verdict'), error); Health.fail($('state'), error); }

  Health.query('hec_state').then(function (rows) { once('state', rows); }, bothFail);
  Health.query('hec_handler').then(function (rows) {
    Health.table($('handler'), rows, [
      { key: 'token_label', label: 'Token' }, { key: 'owner', label: 'Owner' },
      { key: 'events', label: 'Requests' }, { key: 'errors', label: 'Errors' },
      { key: 'reply_codes', label: 'Reply codes' }
    ]);
    once('handler', rows);
  }, function (error) { Health.fail($('handler'), error); once('handler', []); });
  Health.query('hec_totals').then(function (rows) { once('totals', rows[0] || {}); }, function () { once('totals', {}); });

  Health.query('hec_time').then(function (rows) {
    Charts.line($('time'), rows, '_time', seriesKeys(rows, 6));
  }, function (error) { Health.fail($('time'), error); });
  Health.query('hec_errors').then(function (rows) {
    Charts.line($('errors'), rows, '_time', ['handler_issues'], { handler_issues: 'Errors and warnings' });
  }, function (error) { Health.fail($('errors'), error); });
  Health.query('hec_input_errors').then(function (rows) {
    Health.table($('inputErrors'), rows, [
      { key: 'data_source', label: 'Client' }, { key: 'token_label', label: 'HEC token' },
      { key: 'splunk_index', label: 'Index' }, { key: 'sourcetype', label: 'Sourcetype' },
      { key: 'hec_source', label: 'Source' }, { key: 'reply_label', label: 'Result' },
      { key: 'errors', label: 'Errors' }, { key: 'status_message', label: 'Message' }
    ]);
  }, function (error) { Health.fail($('inputErrors'), error); });
  Health.query('hec_conf_load').then(function (rows) {
    Charts.line($('confLoad'), rows, '_time', seriesKeys(rows, 8));
  }, function (error) { Health.fail($('confLoad'), error); });
  Health.query('parse_linebreak').then(function (rows) {
    Health.table($('lineBreak'), rows, [
      { key: 'data_source', label: 'Source' }, { key: 'data_sourcetype', label: 'Sourcetype' }, { key: 'count', label: 'Warnings' }
    ]);
  }, function (error) { Health.fail($('lineBreak'), error); });
  Health.query('parse_time').then(function (rows) {
    Health.table($('timeParse'), rows, [
      { key: 'context', label: 'Context' }, { key: 'count', label: 'Warnings' }
    ]);
  }, function (error) { Health.fail($('timeParse'), error); });
  Health.query('hec_flow').then(function (rows) {
    Charts.flow($('flowChart'), rows, ['data_source', 'token_label', 'flow_index'], 'requests');
    Health.table($('flowTable'), rows, [
      { key: 'data_source', label: 'Client' }, { key: 'token_label', label: 'HEC token' },
      { key: 'splunk_index', label: 'Index' }, { key: 'sourcetype', label: 'Sourcetype' },
      { key: 'events', label: 'Events' }, { key: 'requests', label: 'Requests' }, { key: 'errors', label: 'Errors' }
    ]);
  }, function (error) { Health.fail($('flowChart'), error); });
})();
