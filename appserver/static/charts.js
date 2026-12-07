/* Small dependency-free SVG charts for the health pages. */
var Charts = (function () {
  var COLORS = ['#58a6ff', '#3fb950', '#d29922', '#f85149', '#a371f7', '#79c0ff', '#ff7b72', '#56d364'];

  var esc = Health.esc;

  function labelFont(name) {
    var n = String(name).length;
    if (n <= 8) return 16;
    if (n <= 14) return 14;
    if (n <= 22) return 13;
    if (n <= 32) return 12;
    return 11;
  }

  function labelPx(name, size) {
    return Math.ceil(String(name).length * (size || labelFont(name)) * 0.68);
  }

  function fitText(name, room) {
    var size = labelFont(name);
    var text = String(name);
    if (labelPx(text, size) <= room) return { text: text, size: size };
    while (text.length > 1 && labelPx(text + '\u2026', size) > room) text = text.slice(0, -1);
    return { text: text + '\u2026', size: size };
  }

  function el(node, svg) {
    node.innerHTML = '<div class="chart">' + svg + '</div>';
  }

  function line(node, rows, xKey, yKeys, labels) {
    if (!rows.length) { node.innerHTML = '<p class="note">No data for this chart.</p>'; return; }
    var width = 760, height = 240, pad = 28;
    var max = 0;
    function missing(value) { return value === null || value === undefined || value === '' || isNaN(Number(value)); }
    rows.forEach(function (row) {
      yKeys.forEach(function (key) {
        if (missing(row[key])) return;
        var n = Number(row[key]);
        if (n > max) max = n;
      });
    });
    if (max === 0) max = 1;
    var step = rows.length > 1 ? (width - 2 * pad) / (rows.length - 1) : 0;
    var yOf = function (value) { return height - pad - Number(value) / max * (height - 2 * pad); };
    var svg = '<svg viewBox="0 0 ' + width + ' ' + height + '" width="100%">';
    yKeys.forEach(function (key, series) {
      var segment = [];
      function flush() {
        if (segment.length < 2) { segment = []; return; }
        var dash = key.indexOf('bound') >= 0 ? ' stroke-dasharray="6 4"' : '';
        svg += '<polyline fill="none" stroke="' + COLORS[series % COLORS.length] + '" stroke-width="2"' + dash + ' points="' + segment.join(' ') + '"/>';
        segment = [];
      }
      rows.forEach(function (row, index) {
        if (missing(row[key])) flush();
        else segment.push((pad + index * step) + ',' + yOf(row[key]));
      });
      flush();
    });
    var first = rows[0][xKey], last = rows[rows.length - 1][xKey];
    svg += '<text x="' + pad + '" y="' + (height - 8) + '" fill="#8b949e" font-size="11">' + esc(first || '') + '</text>';
    svg += '<text x="' + (width - pad) + '" y="' + (height - 8) + '" fill="#8b949e" font-size="11" text-anchor="end">' + esc(last || '') + '</text>';
    svg += '</svg>';
    yKeys.forEach(function (key, series) {
      svg += '<span class="pill" style="color:' + COLORS[series % COLORS.length] + ';margin-right:8px;">' + esc((labels && labels[key]) || key) + '</span>';
    });
    el(node, svg);
  }

  function pie(node, rows, labelKey, valueKey, unit) {
    var total = rows.reduce(function (sum, row) { return sum + (Number(row[valueKey]) || 0); }, 0);
    if (!rows.length || total <= 0) { node.innerHTML = '<p class="note">No data for this chart.</p>'; return; }
    var cx = 120, cy = 120, radius = 100, inner = 58;
    var angle = -Math.PI / 2;
    var svg = '<svg viewBox="0 0 240 240" width="240" height="240">';
    rows.forEach(function (row, index) {
      var share = (Number(row[valueKey]) || 0) / total;
      var next = angle + share * Math.PI * 2;
      var large = share > 0.5 ? 1 : 0;
      var path = 'M ' + (cx + Math.cos(angle) * radius) + ' ' + (cy + Math.sin(angle) * radius)
        + ' A ' + radius + ' ' + radius + ' 0 ' + large + ' 1 ' + (cx + Math.cos(next) * radius) + ' ' + (cy + Math.sin(next) * radius)
        + ' L ' + (cx + Math.cos(next) * inner) + ' ' + (cy + Math.sin(next) * inner)
        + ' A ' + inner + ' ' + inner + ' 0 ' + large + ' 0 ' + (cx + Math.cos(angle) * inner) + ' ' + (cy + Math.sin(angle) * inner) + ' Z';
      svg += '<path d="' + path + '" fill="' + COLORS[index % COLORS.length] + '"><title>' + esc(row[labelKey]) + ' ' + Math.round(share * 100) + '%</title></path>';
      angle = next;
    });
    svg += '</svg>';
    var suffix = unit === undefined || unit === null ? ' GB' : unit;
    var legend = rows.map(function (row, index) {
      return '<div><span class="pill" style="color:' + COLORS[index % COLORS.length] + ';">' + esc(row[labelKey]) + '</span> '
        + esc(row[valueKey]) + suffix + '</div>';
    }).join('');
    el(node, '<div style="display:flex;gap:16px;align-items:center;flex-wrap:wrap;">' + svg + '<div>' + legend + '</div></div>');
  }

  // Per column, the total of valueKey for each name.
  function stageTotals(rows, columns, valueKey) {
    var stages = columns.map(function () { return {}; });
    rows.forEach(function (row) {
      columns.forEach(function (col, index) {
        var name = row[col] || 'unknown';
        stages[index][name] = (stages[index][name] || 0) + (Number(row[valueKey]) || 0);
      });
    });
    return stages;
  }

  // One topology row's map columns, with the same fallbacks everywhere.
  function topoFields(row) {
    return {
      site: row.environment || 'unknown',
      host: row.data_source || 'unknown',
      ingest_method: row.ingest_method || 'Other',
      family: row.family || 'unknown',
      endpoint: row.endpoint || 'unknown',
      splunk_index: row.splunk_index || 'unknown'
    };
  }

  function topNames(stage) {
    return Object.keys(stage).sort(function (a, b) { return stage[b] - stage[a]; }).slice(0, 12);
  }

  function flow(node, rows, columns, valueKey, selected, onSelect) {
    if (!rows.length) { node.innerHTML = '<p class="note">No data for this flow.</p>'; return; }
    var names = stageTotals(rows, columns, valueKey).map(topNames);
    if (selected) {
      rows.forEach(function (row) {
        if ((row[columns[0]] || 'unknown') !== selected) return;
        columns.forEach(function (col, index) {
          var name = row[col] || 'unknown';
          if (names[index].indexOf(name) < 0) names[index].push(name);
        });
      });
    }
    var gap = 72;
    var rooms = names.map(function (list) {
      var room = 72;
      list.forEach(function (name) { room = Math.max(room, labelPx(name) + 12); });
      return Math.min(room, 360);
    });
    var xAt = [];
    var cursor = 16;
    rooms.forEach(function (room) {
      xAt.push(cursor);
      cursor += room + gap;
    });
    var width = Math.max(880, cursor - gap + 20);
    var rowH = 40;
    var height = Math.max.apply(null, names.map(function (list) { return list.length; })) * rowH + 28;
    var pos = names.map(function (list) {
      var map = {};
      list.forEach(function (name, index) { map[name] = 24 + index * rowH; });
      return map;
    });
    var hot = {};
    if (selected) {
      rows.forEach(function (row) {
        if ((row[columns[0]] || 'unknown') !== selected) return;
        columns.forEach(function (col, index) { hot[index + '\n' + (row[col] || 'unknown')] = 1; });
      });
    }
    function curve(stage, y1, y2) {
      var x1 = xAt[stage] + rooms[stage] + 8;
      var x2 = xAt[stage + 1] - 16;
      if (x2 < x1 + 24) x2 = x1 + 24;
      var mid = (x1 + x2) / 2;
      return 'M ' + x1 + ' ' + y1 + ' C ' + mid + ' ' + y1 + ', ' + mid + ' ' + y2 + ', ' + x2 + ' ' + y2;
    }
    function drawLinks(match, color, opacity) {
      var out = '';
      for (var stage = 0; stage < columns.length - 1; stage++) {
        var links = {};
        rows.forEach(function (row) {
          var sourceName = row[columns[0]] || 'unknown';
          if (match !== null && ((sourceName === selected) !== match)) return;
          var from = row[columns[stage]] || 'unknown';
          var to = row[columns[stage + 1]] || 'unknown';
          if (pos[stage][from] === undefined || pos[stage + 1][to] === undefined) return;
          var key = from + '\n' + to;
          links[key] = (links[key] || 0) + (Number(row[valueKey]) || 0);
        });
        var amounts = Object.keys(links).map(function (key) { return links[key]; });
        var max = Math.max.apply(null, amounts.concat([1]));
        Object.keys(links).forEach(function (key) {
          var parts = key.split('\n');
          out += '<path d="' + curve(stage, pos[stage][parts[0]], pos[stage + 1][parts[1]])
            + '" stroke="' + color + '" stroke-opacity="' + opacity + '" stroke-width="'
            + Math.max(1.25, Math.min(4, links[key] / max * 4)) + '" fill="none" stroke-linecap="butt"/>';
        });
      }
      return out;
    }
    var hostColor = selected ? tint(selected) : '#58a6ff';
    var svg = '<svg viewBox="0 0 ' + width + ' ' + height + '" width="100%" style="min-width:' + width + 'px" role="img">';
    if (!selected) svg += drawLinks(null, '#58a6ff', '0.35');
    else {
      svg += drawLinks(false, '#58a6ff', '0.12');
      svg += drawLinks(true, hostColor, '0.95');
    }
    names.forEach(function (list, stage) {
      list.forEach(function (name) {
        var onPath = !selected || hot[stage + '\n' + name];
        var fill = !selected || onPath ? '#e6edf3' : '#6e7681';
        if (selected && onPath) fill = hostColor;
        var pick = stage === 0 ? ' data-pick="' + esc(name) + '"' : '';
        var weight = selected && onPath ? ' font-weight="700"' : '';
        var fitted = fitText(name, rooms[stage] - 8);
        svg += '<text x="' + xAt[stage] + '" y="' + (pos[stage][name] + 4) + '" fill="' + fill
          + '" font-size="' + fitted.size + '"' + weight + pick + '><title>' + esc(name) + '</title>' + esc(fitted.text) + '</text>';
      });
    });
    svg += '</svg>';
    el(node, svg);
    if (onSelect) {
      Array.prototype.forEach.call(node.querySelectorAll('text[data-pick]'), function (text) {
        text.style.cursor = 'pointer';
        text.addEventListener('click', function () { onSelect(text.getAttribute('data-pick')); });
      });
    }
  }

  function compact(value) {
    var n = Number(value) || 0;
    if (n >= 1e9) return (n / 1e9).toFixed(1).replace(/\.0$/, '') + 'B';
    if (n >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
    if (n >= 1e4) return (n / 1e3).toFixed(1).replace(/\.0$/, '') + 'K';
    return Math.round(n).toLocaleString();
  }

  function tint(name) {
    var palette = ['#3dd6c6', '#4c8dff', '#7c5cff', '#3fb950', '#d29922', '#f778ba', '#79c0ff', '#ff7b72'];
    var hash = 0;
    for (var i = 0; i < name.length; i++) hash = (hash + name.charCodeAt(i) * (i + 1)) % palette.length;
    return palette[hash];
  }

  return { line: line, pie: pie, flow: flow, topoFields: topoFields, compact: compact };
})();
