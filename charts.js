/* ==========================================================================
   Repo Inspector — 本地图表库（零依赖，SVG / Canvas 手写）
   提供：radar / treemap / sunburst / donut / hbar / graph
   所有图表在容器内自绘，悬停提示使用容器内浮层，不引入任何外部资源。
   ========================================================================== */
(function () {
  'use strict';

  var SVG_NS = 'http://www.w3.org/2000/svg';

  var PALETTE = [
    '#4f46e5', '#0ea5e9', '#10b981', '#f59e0b',
    '#ef4444', '#8b5cf6', '#14b8a6', '#f97316', '#64748b'
  ];

  // 图表配色跟随 data-theme 切换，保证深色模式下文字与连线对比度充足
  var THEMES = {
    light: {
      surface: '#ffffff',
      grid: '#e2e8f0',
      gridSoft: '#f1f5f9',
      axis: '#cbd5e1',
      text: '#475569',
      textStrong: '#1e293b',
      textMuted: '#64748b',
      accent: '#4f46e5',
      nodeStroke: '#ffffff',
      edge: '100, 116, 139',
      edgeHot: '79, 70, 229',
      cycle: '225, 29, 72',
      label: '#334155',
      hover: '#0f172a'
    },
    dark: {
      surface: '#0f1a2b',
      grid: '#1e293b',
      gridSoft: '#1e293b',
      axis: '#334155',
      text: '#cbd5e1',
      textStrong: '#f1f5f9',
      textMuted: '#94a3b8',
      accent: '#a5b4fc',
      nodeStroke: '#0b1220',
      edge: '148, 163, 184',
      edgeHot: '165, 180, 252',
      cycle: '251, 113, 133',
      label: '#e2e8f0',
      hover: '#f8fafc'
    }
  };

  function isDarkTheme() {
    return document.documentElement.getAttribute('data-theme') === 'dark';
  }

  function theme() {
    return isDarkTheme() ? THEMES.dark : THEMES.light;
  }

  var LANGUAGE_COLOR = {
    Python: '#4f46e5',
    JavaScript: '#f59e0b',
    TypeScript: '#0ea5e9',
    'C': '#10b981',
    'C++': '#059669',
    'C/C++ 头文件': '#14b8a6',
    Java: '#b07219',
    'C#': '#68217a',
    Go: '#00add8',
    Rust: '#dea584',
    Ruby: '#cc342d',
    PHP: '#7a86b8',
    Vue: '#41b883',
    Svelte: '#ff3e00',
    HTML: '#e34c26',
    CSS: '#2965f1'
  };

  function languageColor(lang) {
    return LANGUAGE_COLOR[lang] || '#64748b';
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmt(value) {
    if (value == null || Number.isNaN(Number(value))) return '-';
    return Number(value).toLocaleString('zh-CN');
  }

  function clamp(value, low, high) {
    return Math.max(low, Math.min(high, value));
  }

  function svgEl(tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        node.setAttribute(key, attrs[key]);
      });
    }
    return node;
  }

  function truncateText(text, max) {
    var value = String(text == null ? '' : text);
    if (value.length <= max) return value;
    return value.slice(0, Math.max(1, max - 1)) + '…';
  }

  function lighten(hex, ratio) {
    var num = parseInt(hex.slice(1), 16);
    var r = (num >> 16) & 255;
    var g = (num >> 8) & 255;
    var b = num & 255;
    r = Math.round(r + (255 - r) * ratio);
    g = Math.round(g + (255 - g) * ratio);
    b = Math.round(b + (255 - b) * ratio);
    return 'rgb(' + r + ',' + g + ',' + b + ')';
  }

  // ---------------------------------------------------------------- 工具层
  function prep(container) {
    container.classList.add('chart-surface');
    container.innerHTML = '';
    var stage = document.createElement('div');
    stage.className = 'chart-stage';
    container.appendChild(stage);
    var tip = document.createElement('div');
    tip.className = 'chart-tooltip';
    container.appendChild(tip);
    return {
      tip: tip,
      stage: stage,
      w: stage.clientWidth || container.clientWidth || 600,
      h: stage.clientHeight || container.clientHeight || 360
    };
  }

  function emptyHint(container, text) {
    var div = document.createElement('div');
    div.className = 'chart-empty';
    div.textContent = text;
    var stage = container.querySelector('.chart-stage');
    (stage || container).appendChild(div);
  }

  function moveTip(container, tip, event) {
    var rect = container.getBoundingClientRect();
    var x = event.clientX - rect.left + 14;
    var y = event.clientY - rect.top + 14;
    if (x + tip.offsetWidth > rect.width - 6) {
      x = Math.max(4, event.clientX - rect.left - tip.offsetWidth - 14);
    }
    if (y + tip.offsetHeight > rect.height - 6) {
      y = Math.max(4, event.clientY - rect.top - tip.offsetHeight - 14);
    }
    tip.style.left = x + 'px';
    tip.style.top = y + 'px';
  }

  function bindTip(container, tip, node, htmlBuilder) {
    node.addEventListener('mouseenter', function (event) {
      tip.innerHTML = htmlBuilder();
      tip.style.display = 'block';
      moveTip(container, tip, event);
    });
    node.addEventListener('mousemove', function (event) {
      moveTip(container, tip, event);
    });
    node.addEventListener('mouseleave', function () {
      tip.style.display = 'none';
    });
  }

  // ---------------------------------------------------------------- 雷达图
  function radar(container, dims) {
    var env = prep(container);
    if (!dims || !dims.length) { emptyHint(container, '暂无健康度维度数据'); return; }
    var colors = theme();

    var cw = Math.max(280, env.w);
    var ch = Math.max(260, env.h);
    var cx = cw / 2;
    var cy = ch / 2 + 4;
    var radius = Math.max(70, Math.min(cw, ch) / 2 - 46);
    var n = dims.length;

    var root = svgEl('svg', {
      width: '100%', height: '100%',
      viewBox: '0 0 ' + cw + ' ' + ch,
      role: 'img', 'aria-label': '健康度五维雷达图'
    });

    function angle(i) {
      return -Math.PI / 2 + i * 2 * Math.PI / n;
    }
    function pt(i, r) {
      return [cx + r * Math.cos(angle(i)), cy + r * Math.sin(angle(i))];
    }
    function polygonPoints(scale) {
      var points = [];
      for (var i = 0; i < n; i += 1) {
        var p = pt(i, radius * scale);
        points.push(p[0].toFixed(2) + ',' + p[1].toFixed(2));
      }
      return points.join(' ');
    }

    [0.2, 0.4, 0.6, 0.8, 1].forEach(function (scale) {
      root.appendChild(svgEl('polygon', {
        points: polygonPoints(scale),
        fill: scale === 1 ? colors.surface : 'none',
        stroke: colors.grid,
        'stroke-width': 1
      }));
    });

    for (var i = 0; i < n; i += 1) {
      var axis = pt(i, radius);
      root.appendChild(svgEl('line', {
        x1: cx, y1: cy, x2: axis[0], y2: axis[1],
        stroke: colors.grid, 'stroke-width': 1
      }));
    }

    var dataPoints = [];
    dims.forEach(function (dim, idx) {
      var score = clamp(Number(dim.score) || 0, 0, 100);
      dataPoints.push(pt(idx, radius * score / 100));
    });
    root.appendChild(svgEl('polygon', {
      points: dataPoints.map(function (p) {
        return p[0].toFixed(2) + ',' + p[1].toFixed(2);
      }).join(' '),
      fill: 'rgba(99, 102, 241, 0.18)',
      stroke: '#6366f1',
      'stroke-width': 2,
      'stroke-linejoin': 'round'
    }));

    dims.forEach(function (dim, idx) {
      var labelPos = pt(idx, radius + 20);
      var cos = Math.cos(angle(idx));
      var anchor = cos > 0.35 ? 'start' : (cos < -0.35 ? 'end' : 'middle');
      var text = svgEl('text', {
        x: labelPos[0], y: labelPos[1],
        'text-anchor': anchor,
        'font-size': 11,
        fill: colors.text,
        'dominant-baseline': 'middle'
      });
      var nameTspan = svgEl('tspan', { x: labelPos[0], dy: '-0.35em' });
      nameTspan.textContent = dim.name;
      var scoreTspan = svgEl('tspan', {
        x: labelPos[0], dy: '1.25em',
        'font-weight': 700, fill: colors.accent
      });
      scoreTspan.textContent = (Number(dim.score) || 0).toFixed(1) + ' 分';
      text.appendChild(nameTspan);
      text.appendChild(scoreTspan);
      root.appendChild(text);

      var dot = svgEl('circle', {
        cx: dataPoints[idx][0], cy: dataPoints[idx][1], r: 4,
        fill: '#6366f1', stroke: colors.nodeStroke, 'stroke-width': 1.5
      });
      var hit = svgEl('circle', {
        cx: dataPoints[idx][0], cy: dataPoints[idx][1], r: 12,
        fill: 'transparent', style: 'cursor:pointer'
      });
      bindTip(container, env.tip, hit, function () {
        return '<b>' + escapeHtml(dim.name) + '</b><br>' +
          '得分 ' + escapeHtml((Number(dim.score) || 0).toFixed(1)) + ' / 100' +
          ' · 权重 ' + Math.round((Number(dim.weight) || 0) * 100) + '%<br>' +
          '<span class="tip-dim">' + escapeHtml(dim.detail || '') + '</span>';
      });
      root.appendChild(dot);
      root.appendChild(hit);
    });

    env.stage.appendChild(root);
  }

  // ---------------------------------------------------------------- 树图
  function squarify(items, rect) {
    var result = [];
    var list = items.filter(function (item) { return item.value > 0; })
      .slice()
      .sort(function (a, b) { return b.value - a.value; });
    if (!list.length || rect.w <= 0 || rect.h <= 0) return result;

    var total = list.reduce(function (sum, item) { return sum + item.value; }, 0);
    var scale = rect.w * rect.h / total;
    var areas = list.map(function (item) {
      return { item: item, area: item.value * scale };
    });

    var x = rect.x;
    var y = rect.y;
    var w = rect.w;
    var h = rect.h;

    function worst(row, side) {
      var sum = 0;
      var maxA = -Infinity;
      var minA = Infinity;
      row.forEach(function (r) {
        sum += r.area;
        if (r.area > maxA) maxA = r.area;
        if (r.area < minA) minA = r.area;
      });
      if (sum <= 0 || minA <= 0) return Infinity;
      var s2 = sum * sum;
      var side2 = side * side;
      return Math.max(side2 * maxA / s2, s2 / (side2 * minA));
    }

    function layoutRow(row) {
      var area = row.reduce(function (sum, r) { return sum + r.area; }, 0);
      if (w >= h) {
        var rw = area / h;
        var ry = y;
        row.forEach(function (r) {
          var rh = r.area / rw;
          result.push({ item: r.item, x: x, y: ry, w: rw, h: rh });
          ry += rh;
        });
        x += rw;
        w -= rw;
      } else {
        var rh2 = area / w;
        var rx = x;
        row.forEach(function (r) {
          var rw2 = r.area / rh2;
          result.push({ item: r.item, x: rx, y: y, w: rw2, h: rh2 });
          rx += rw2;
        });
        y += rh2;
        h -= rh2;
      }
    }

    var row = [];
    var idx = 0;
    while (idx < areas.length) {
      var side = Math.min(w, h);
      var current = areas[idx];
      if (!row.length || worst(row.concat([current]), side) <= worst(row, side)) {
        row.push(current);
        idx += 1;
      } else {
        layoutRow(row);
        row = [];
      }
    }
    if (row.length) layoutRow(row);
    return result;
  }

  function treemap(container, tree, options) {
    var opts = options || {};
    var env = prep(container);
    if (!tree || !tree.children || !tree.children.length) {
      emptyHint(container, '没有可绘制的目录数据');
      return;
    }
    var colors = theme();

    var crumb = document.createElement('div');
    crumb.className = 'treemap-crumb';
    container.insertBefore(crumb, env.stage);

    var cw = Math.max(300, env.stage.clientWidth || env.w);
    var ch = Math.max(220, (env.stage.clientHeight || env.h) - 2);
    var root = svgEl('svg', {
      width: '100%', height: '100%',
      viewBox: '0 0 ' + cw + ' ' + ch,
      role: 'img', 'aria-label': '目录结构树图'
    });
    env.stage.appendChild(root);

    var stack = [tree];

    function childrenOf(node) {
      return (node.children || []).map(function (child, i) {
        return {
          node: child,
          value: Math.max(1, Number(child.value) || 1),
          baseColor: stack.length === 1
            ? PALETTE[i % PALETTE.length]
            : null
        };
      });
    }

    function paintNode(node, rect, color, depth, siblings) {
      if (rect.w < 3 || rect.h < 3) return;

      var hasChildren = !!(node.children && node.children.length);
      var canExpand = hasChildren && rect.w > 72 && rect.h > 52 && depth < 3;

      var rectEl = svgEl('rect', {
        x: rect.x, y: rect.y, width: rect.w, height: rect.h,
        rx: 2, ry: 2,
        fill: color,
        'fill-opacity': hasChildren && !canExpand ? 0.78 : 0.94,
        stroke: colors.nodeStroke,
        'stroke-width': 1,
        style: hasChildren ? 'cursor:zoom-in' : 'cursor:default'
      });
      root.appendChild(rectEl);

      var glyph = null;
      if (canExpand) {
        var headH = 17;
        var headText = svgEl('text', {
          x: rect.x + 5, y: rect.y + 12,
          'font-size': 10.5, 'font-weight': 600, fill: '#ffffff'
        });
        headText.textContent = truncateText(node.name, Math.max(3, Math.floor((rect.w - 10) / 6.4)));
        root.appendChild(headText);

        // 用白色透明条模拟 header 分割
        root.appendChild(svgEl('line', {
          x1: rect.x, y1: rect.y + headH,
          x2: rect.x + rect.w, y2: rect.y + headH,
          stroke: 'rgba(255,255,255,0.55)', 'stroke-width': 1
        }));

        var inner = {
          x: rect.x + 1, y: rect.y + headH + 1,
          w: Math.max(0, rect.w - 2), h: Math.max(0, rect.h - headH - 2)
        };
        var cells = squarify(childrenOf(node), inner);
        cells.forEach(function (cell, i) {
          var childColor = depth === 0
            ? (cell.item.baseColor || PALETTE[i % PALETTE.length])
            : lighten(colorToHex(color), 0.08 + (i % 3) * 0.1);
          paintNode(cell.item.node, {
            x: cell.x + 1, y: cell.y + 1,
            w: Math.max(0, cell.w - 2), h: Math.max(0, cell.h - 2)
          }, childColor, depth + 1, cells.length);
        });
      } else {
        var label = String(node.name || '');
        var maxChars = Math.floor((rect.w - 10) / 6.1);
        if (rect.h >= 20 && maxChars >= 3) {
          glyph = svgEl('text', {
            x: rect.x + 5,
            y: rect.y + Math.max(14, Math.min(rect.h - 8, rect.h / 2 + 4)),
            'font-size': 10.5,
            fill: '#ffffff',
            style: 'pointer-events:none'
          });
          glyph.textContent = truncateText(label, maxChars);
          root.appendChild(glyph);
        }
        if (rect.h >= 38 && rect.w >= 64) {
          var valueText = svgEl('text', {
            x: rect.x + 5, y: rect.y + Math.max(28, Math.min(rect.h - 6, rect.h / 2 + 20)),
            'font-size': 9.5, fill: 'rgba(255,255,255,0.85)',
            style: 'pointer-events:none'
          });
          valueText.textContent = fmt(node.value) + ' 行';
          root.appendChild(valueText);
        }
      }

      var tipNode = hasChildren && canExpand
        ? svgEl('rect', {
            x: rect.x, y: rect.y, width: rect.w, height: 17,
            fill: 'transparent', style: 'cursor:zoom-in'
          })
        : rectEl;

      bindTip(container, env.tip, tipNode, function () {
        return '<b>' + escapeHtml(node.name || '') + '</b><br>' +
          '<span class="tip-dim">' + escapeHtml(node.path || '(根)') + '</span><br>' +
          '有效行数：' + fmt(node.value) + '<br>' +
          '代码行数：' + fmt(node.code_lines) + '<br>' +
          '文件数：' + fmt(node.files) +
          (hasChildren ? '<br><span class="tip-dim">点击可下钻查看子目录</span>' : '');
      });

      if (hasChildren && canExpand) {
        var zoomTarget = tipNode;
        zoomTarget.addEventListener('click', function () {
          stack.push(node);
          render();
        });
      }
    }

    function colorToHex(color) {
      if (color.charAt(0) === '#') return color;
      var match = color.match(/\d+/g);
      if (!match || match.length < 3) return '#64748b';
      var hex = '#';
      for (var i = 0; i < 3; i += 1) {
        var part = clamp(parseInt(match[i], 10), 0, 255).toString(16);
        hex += part.length === 1 ? '0' + part : part;
      }
      return hex;
    }

    function render() {
      crumb.innerHTML = '';
      stack.forEach(function (node, idx) {
        if (idx > 0) {
          var sep = document.createElement('span');
          sep.textContent = '/';
          sep.style.color = '#cbd5e1';
          crumb.appendChild(sep);
        }
        var button = document.createElement('button');
        button.type = 'button';
        button.textContent = idx === 0 ? '全部' : node.name;
        button.title = node.path || '';
        if (idx === stack.length - 1) button.classList.add('current');
        button.addEventListener('click', function () {
          stack.length = idx + 1;
          render();
        });
        crumb.appendChild(button);
      });

      while (root.firstChild) root.removeChild(root.firstChild);
      env.tip.style.display = 'none';

      var top = stack[stack.length - 1];
      var area = { x: 4, y: 4, w: cw - 8, h: ch - 8 };
      var items = childrenOf(top);
      if (!items.length) {
        paintNode(top, area, PALETTE[0], 0, 1);
        return;
      }
      var cells = squarify(items, area);
      cells.forEach(function (cell, i) {
        paintNode(cell.item.node, {
          x: cell.x + 1, y: cell.y + 1,
          w: Math.max(0, cell.w - 2), h: Math.max(0, cell.h - 2)
        }, cell.item.baseColor || PALETTE[i % PALETTE.length], 0, cells.length);
      });
    }

    render();
  }

  // ---------------------------------------------------------------- 旭日图
  function arcPath(cx, cy, rIn, rOut, a0, a1) {
    var large = a1 - a0 > Math.PI ? 1 : 0;
    var x0 = cx + rOut * Math.cos(a0);
    var y0 = cy + rOut * Math.sin(a0);
    var x1 = cx + rOut * Math.cos(a1);
    var y1 = cy + rOut * Math.sin(a1);
    var x2 = cx + rIn * Math.cos(a1);
    var y2 = cy + rIn * Math.sin(a1);
    var x3 = cx + rIn * Math.cos(a0);
    var y3 = cy + rIn * Math.sin(a0);
    return 'M' + x0.toFixed(2) + ',' + y0.toFixed(2) +
      ' A' + rOut.toFixed(2) + ',' + rOut.toFixed(2) + ' 0 ' + large + ' 1 ' +
      x1.toFixed(2) + ',' + y1.toFixed(2) +
      ' L' + x2.toFixed(2) + ',' + y2.toFixed(2) +
      ' A' + rIn.toFixed(2) + ',' + rIn.toFixed(2) + ' 0 ' + large + ' 0 ' +
      x3.toFixed(2) + ',' + y3.toFixed(2) + ' Z';
  }

  function sunburst(container, data) {
    var env = prep(container);
    var modules = (data || []).filter(function (m) { return (Number(m.value) || 0) > 0; });
    var total = modules.reduce(function (sum, m) { return sum + (Number(m.value) || 0); }, 0);
    if (!total) { emptyHint(container, '暂无模块 / 语言数据'); return; }
    var colors = theme();

    var MAX_MODULES = 12;
    if (modules.length > MAX_MODULES) {
      var keep = modules.slice(0, MAX_MODULES - 1);
      var rest = modules.slice(MAX_MODULES - 1);
      var restValue = rest.reduce(function (sum, m) { return sum + (Number(m.value) || 0); }, 0);
      modules = keep.concat([{ name: '其他模块 (…)', value: restValue, children: [] }]);
    }
    modules = modules.map(function (module, index) {
      var langs = (module.children || []).filter(function (c) { return (Number(c.value) || 0) > 0; });
      if (langs.length > 5) {
        var keepL = langs.slice(0, 4);
        var restL = langs.slice(4);
        keepL = keepL.concat([{
          name: '其他',
          value: restL.reduce(function (sum, c) { return sum + (Number(c.value) || 0); }, 0)
        }]);
        langs = keepL;
      }
      return { name: module.name, value: Number(module.value) || 0, children: langs, color: PALETTE[index % PALETTE.length] };
    });

    var cw = Math.max(300, env.w);
    var ch = Math.max(260, env.h);
    var cx = cw / 2;
    var cy = ch / 2;
    var R = Math.min(cw, ch) / 2 - 12;
    var r0 = R * 0.16;
    var r1 = R * 0.58;
    var r2 = R * 0.97;

    var root = svgEl('svg', {
      width: '100%', height: '100%',
      viewBox: '0 0 ' + cw + ' ' + ch,
      role: 'img', 'aria-label': '模块与语言代码量旭日图'
    });

    var centerText = svgEl('text', {
      x: cx, y: cy - 2, 'text-anchor': 'middle', 'font-size': 11, fill: colors.text,
      'font-weight': 600
    });
    centerText.textContent = '有效行数';
    root.appendChild(centerText);
    var centerValue = svgEl('text', {
      x: cx, y: cy + 14, 'text-anchor': 'middle', 'font-size': 12, fill: colors.accent,
      'font-weight': 700
    });
    centerValue.textContent = fmt(total);
    root.appendChild(centerValue);

    var angle = -Math.PI / 2;
    modules.forEach(function (module) {
      var sweep = module.value / total * Math.PI * 2;
      var a0 = angle;
      var a1 = angle + sweep;
      angle = a1;

      var path = svgEl('path', {
        d: arcPath(cx, cy, r0, r1, a0 + 0.004, Math.max(a0 + 0.004, a1 - 0.004)),
        fill: module.color,
        stroke: colors.nodeStroke,
        'stroke-width': 1.5
      });
      root.appendChild(path);
      bindTip(container, env.tip, path, function () {
        return '<b>' + escapeHtml(module.name) + '</b><br>' +
          '有效行数：' + fmt(module.value) +
          '（' + (module.value / total * 100).toFixed(1) + '%）';
      });

      if (sweep > 0.26) {
        var mid = (a0 + a1) / 2;
        var labelR = (r0 + r1) / 2;
        var label = svgEl('text', {
          x: cx + labelR * Math.cos(mid),
          y: cy + labelR * Math.sin(mid),
          'text-anchor': 'middle',
          'dominant-baseline': 'middle',
          'font-size': 10.5,
          fill: '#ffffff',
          transform: 'rotate(' + ((mid * 180 / Math.PI + 90) % 360) + ' ' +
            (cx + labelR * Math.cos(mid)).toFixed(2) + ' ' +
            (cy + labelR * Math.sin(mid)).toFixed(2) + ')',
          style: 'pointer-events:none'
        });
        label.textContent = truncateText(module.name, Math.max(3, Math.floor(sweep * labelR / 6.5)));
        root.appendChild(label);
      }

      var childAngle = a0;
      (module.children || []).forEach(function (child) {
        var childSweep = (Number(child.value) || 0) / total * Math.PI * 2;
        var c0 = childAngle;
        var c1 = childAngle + childSweep;
        childAngle = c1;
        var childPath = svgEl('path', {
          d: arcPath(cx, cy, r1 + 1, r2, c0 + 0.004, Math.max(c0 + 0.004, c1 - 0.004)),
          fill: lighten(module.color, 0.42),
          stroke: colors.nodeStroke,
          'stroke-width': 1
        });
        root.appendChild(childPath);
        bindTip(container, env.tip, childPath, function () {
          return '<b>' + escapeHtml(module.name) + ' · ' + escapeHtml(child.name) + '</b><br>' +
            '有效行数：' + fmt(child.value) +
            '（' + (child.value / total * 100).toFixed(1) + '%）';
        });
      });
    });

    env.stage.appendChild(root);
  }

  // ---------------------------------------------------------------- 环形图
  function donut(container, data) {
    var env = prep(container);
    var items = (data || []).filter(function (d) { return (Number(d.value) || 0) > 0; });
    var total = items.reduce(function (sum, d) { return sum + (Number(d.value) || 0); }, 0);
    if (!total) { emptyHint(container, '暂无文件类型数据'); return; }
    var colors = theme();

    var legend = document.createElement('div');
    legend.className = 'mini-legend';
    items.forEach(function (item, index) {
      var chip = document.createElement('span');
      var sw = document.createElement('span');
      sw.className = 'sw';
      sw.style.background = PALETTE[index % PALETTE.length];
      chip.appendChild(sw);
      chip.appendChild(document.createTextNode(item.name + ' · ' + fmt(item.value)));
      legend.appendChild(chip);
    });
    container.appendChild(legend);

    var cw = Math.max(260, env.stage.clientWidth || env.w);
    var ch = Math.max(140, env.stage.clientHeight || (env.h - 56));
    var cx = cw / 2;
    var cy = ch / 2;
    var R = Math.min(cw, ch) / 2 - 8;
    var rIn = R * 0.56;
    var rOut = R * 0.92;

    var root = svgEl('svg', {
      width: '100%', height: '100%',
      viewBox: '0 0 ' + cw + ' ' + ch,
      role: 'img', 'aria-label': '文件类型分布环形图'
    });

    var angle = -Math.PI / 2;
    items.forEach(function (item, index) {
      var sweep = (Number(item.value) || 0) / total * Math.PI * 2;
      var a0 = angle;
      var a1 = angle + sweep;
      angle = a1;
      var color = PALETTE[index % PALETTE.length];
      var path = svgEl('path', {
        d: arcPath(cx, cy, rIn, rOut, a0 + 0.006, Math.max(a0 + 0.006, a1 - 0.006)),
        fill: color,
        stroke: colors.nodeStroke,
        'stroke-width': 2
      });
      root.appendChild(path);
      bindTip(container, env.tip, path, function () {
        return '<b>' + escapeHtml(item.name) + '</b><br>' +
          fmt(item.value) + ' 个文件（' + (item.value / total * 100).toFixed(1) + '%）';
      });
    });

    var centerLabel = svgEl('text', {
      x: cx, y: cy - 3, 'text-anchor': 'middle', 'font-size': 11, fill: colors.textMuted
    });
    centerLabel.textContent = '全部文件';
    root.appendChild(centerLabel);
    var centerTotal = svgEl('text', {
      x: cx, y: cy + 15, 'text-anchor': 'middle', 'font-size': 15, fill: colors.textStrong,
      'font-weight': 700
    });
    centerTotal.textContent = fmt(total) + ' 个';
    root.appendChild(centerTotal);

    env.stage.appendChild(root);
  }

  // ---------------------------------------------------------------- 条形图
  function hbar(container, rows, options) {
    var opts = options || {};
    var env = prep(container);
    if (!rows || !rows.length) {
      emptyHint(container, opts.emptyText || '暂无数据');
      return;
    }
    var colors = theme();

    var cw = Math.max(280, env.w);
    var ch = Math.max(160, env.h);
    var labelW = clamp(cw * 0.30, 84, 170);
    var rightPad = 44;
    var topPad = 10;
    var bottomPad = 16;
    var plotX = labelW;
    var plotW = Math.max(40, cw - labelW - rightPad);
    var plotH = Math.max(40, ch - topPad - bottomPad);

    var maxValue = Math.max(
      Number(opts.threshold) || 0,
      rows.reduce(function (max, row) { return Math.max(max, Number(row.value) || 0); }, 0),
      1
    );
    var domain = maxValue * 1.06;

    var root = svgEl('svg', {
      width: '100%', height: '100%',
      viewBox: '0 0 ' + cw + ' ' + ch,
      role: 'img', 'aria-label': opts.ariaLabel || '横向条形图'
    });

    [0.25, 0.5, 0.75, 1].forEach(function (fraction) {
      var x = plotX + plotW * fraction;
      root.appendChild(svgEl('line', {
        x1: x, y1: topPad, x2: x, y2: topPad + plotH,
        stroke: colors.gridSoft, 'stroke-width': 1
      }));
    });

    var rowH = plotH / rows.length;
    var barH = Math.min(18, rowH * 0.56);

    rows.forEach(function (row, index) {
      var y = topPad + index * rowH + (rowH - barH) / 2;
      var value = Math.max(0, Number(row.value) || 0);
      var width = value / domain * plotW;
      var color = row.color || '#4f46e5';

      var label = svgEl('text', {
        x: labelW - 8,
        y: y + barH / 2,
        'text-anchor': 'end',
        'dominant-baseline': 'middle',
        'font-size': 10.5,
        fill: colors.text
      });
      label.textContent = truncateText(row.label, Math.max(4, Math.floor((labelW - 14) / 6)));
      root.appendChild(label);

      var bar = svgEl('rect', {
        x: plotX, y: y, width: Math.max(1, width), height: barH,
        rx: 3, ry: 3, fill: color, 'fill-opacity': 0.92
      });
      root.appendChild(bar);

      var valueText = svgEl('text', {
        x: plotX + width + 6,
        y: y + barH / 2,
        'dominant-baseline': 'middle',
        'font-size': 10.5,
        'font-weight': 600,
        fill: color
      });
      valueText.textContent = fmt(value);
      root.appendChild(valueText);

      var hit = svgEl('rect', {
        x: plotX, y: topPad + index * rowH,
        width: plotW, height: rowH,
        fill: 'transparent', style: 'cursor:pointer'
      });
      bindTip(container, env.tip, hit, function () {
        return row.tip || ('<b>' + escapeHtml(row.label) + '</b><br>数值：' + fmt(value));
      });
      root.appendChild(hit);
    });

    if (opts.threshold != null) {
      var threshold = Number(opts.threshold) || 0;
      var tx = plotX + threshold / domain * plotW;
      root.appendChild(svgEl('line', {
        x1: tx, y1: topPad - 4, x2: tx, y2: topPad + plotH + 2,
        stroke: opts.thresholdColor || '#f59e0b',
        'stroke-width': 1.2,
        'stroke-dasharray': '4 3'
      }));
      var thresholdText = svgEl('text', {
        x: tx + 3, y: topPad + 4, 'font-size': 9.5,
        fill: opts.thresholdColor || '#f59e0b'
      });
      thresholdText.textContent = '阈值 ' + threshold;
      root.appendChild(thresholdText);
    }

    env.stage.appendChild(root);
  }

  // ---------------------------------------------------------------- 复杂度热点散点雷达
  var LEVEL_COLOR = {
    '高危': '#ef4444',
    '警戒': '#f59e0b',
    '关注': '#0ea5e9',
    '健康': '#10b981'
  };

  function hotspot(container, items, options) {
    var opts = options || {};
    var env = prep(container);
    var list = (items || []).filter(function (item) {
      return item && item.lines_code != null && item.complexity != null;
    });
    if (!list.length) {
      emptyHint(container, opts.emptyText || '暂无热点数据');
      return;
    }
    var colors = theme();

    var legend = document.createElement('div');
    legend.className = 'mini-legend';
    Object.keys(LEVEL_COLOR).forEach(function (level) {
      var chip = document.createElement('span');
      var sw = document.createElement('span');
      sw.className = 'sw';
      sw.style.background = LEVEL_COLOR[level];
      chip.appendChild(sw);
      chip.appendChild(document.createTextNode(level));
      legend.appendChild(chip);
    });
    container.appendChild(legend);

    var cw = Math.max(300, env.w);
    var ch = Math.max(220, env.h);
    var pad = { top: 16, right: 20, bottom: 38, left: 50 };
    var plotW = Math.max(60, cw - pad.left - pad.right);
    var plotH = Math.max(60, ch - pad.top - pad.bottom);

    var maxX = Math.max(1, list.reduce(function (m, i) { return Math.max(m, Number(i.lines_code) || 0); }, 0));
    var maxY = Math.max(1, list.reduce(function (m, i) { return Math.max(m, Number(i.complexity) || 0); }, 0));
    var maxFan = Math.max(1, list.reduce(function (m, i) {
      return Math.max(m, (Number(i.fan_in) || 0) + (Number(i.fan_out) || 0));
    }, 0));

    function scaleX(value) {
      return pad.left + Math.log(1 + Math.max(0, value)) / Math.log(1 + maxX) * plotW;
    }
    function scaleY(value) {
      return pad.top + plotH - Math.log(1 + Math.max(0, value)) / Math.log(1 + maxY) * plotH;
    }
    function radiusOf(item) {
      var fan = (Number(item.fan_in) || 0) + (Number(item.fan_out) || 0);
      return 4 + 11 * Math.sqrt(fan / maxFan);
    }

    var root = svgEl('svg', {
      width: '100%', height: '100%',
      viewBox: '0 0 ' + cw + ' ' + ch,
      role: 'img', 'aria-label': opts.ariaLabel || '复杂度与异味热点散点图'
    });

    [0.25, 0.5, 0.75, 1].forEach(function (fraction) {
      var y = pad.top + plotH * (1 - fraction);
      root.appendChild(svgEl('line', {
        x1: pad.left, y1: y, x2: pad.left + plotW, y2: y,
        stroke: colors.gridSoft, 'stroke-width': 1
      }));
      var x = pad.left + plotW * fraction;
      root.appendChild(svgEl('line', {
        x1: x, y1: pad.top, x2: x, y2: pad.top + plotH,
        stroke: colors.gridSoft, 'stroke-width': 1
      }));

      var xLabel = svgEl('text', {
        x: x, y: pad.top + plotH + 14, 'text-anchor': 'middle',
        'font-size': 9.5, fill: colors.textMuted
      });
      xLabel.textContent = fmt(Math.round(Math.pow(1 + maxX, fraction) - 1));
      root.appendChild(xLabel);

      var yLabel = svgEl('text', {
        x: pad.left - 6, y: y, 'text-anchor': 'end', 'dominant-baseline': 'middle',
        'font-size': 9.5, fill: colors.textMuted
      });
      yLabel.textContent = fmt(Math.round(Math.pow(1 + maxY, fraction) - 1));
      root.appendChild(yLabel);
    });

    root.appendChild(svgEl('line', {
      x1: pad.left, y1: pad.top + plotH, x2: pad.left + plotW, y2: pad.top + plotH,
      stroke: colors.axis, 'stroke-width': 1
    }));
    root.appendChild(svgEl('line', {
      x1: pad.left, y1: pad.top, x2: pad.left, y2: pad.top + plotH,
      stroke: colors.axis, 'stroke-width': 1
    }));

    var xTitle = svgEl('text', {
      x: pad.left + plotW / 2, y: ch - 8, 'text-anchor': 'middle',
      'font-size': 10.5, fill: colors.text
    });
    xTitle.textContent = '代码行数（对数刻度）';
    root.appendChild(xTitle);

    var yTitle = svgEl('text', {
      x: 12, y: pad.top + plotH / 2, 'text-anchor': 'middle',
      'font-size': 10.5, fill: colors.text,
      transform: 'rotate(-90 12 ' + (pad.top + plotH / 2) + ')'
    });
    yTitle.textContent = '估算圈复杂度（对数）';
    root.appendChild(yTitle);

    list.slice().sort(function (a, b) {
      return ((Number(b.fan_in) || 0) + (Number(b.fan_out) || 0)) -
        ((Number(a.fan_in) || 0) + (Number(a.fan_out) || 0));
    }).forEach(function (item) {
      var circle = svgEl('circle', {
        cx: scaleX(item.lines_code).toFixed(2),
        cy: scaleY(item.complexity).toFixed(2),
        r: radiusOf(item).toFixed(2),
        fill: LEVEL_COLOR[item.level] || '#64748b',
        'fill-opacity': 0.72,
        stroke: colors.nodeStroke,
        'stroke-width': 1,
        style: 'cursor:pointer'
      });
      bindTip(container, env.tip, circle, function () {
        return '<b>' + escapeHtml(item.file || '') + '</b><br>' +
          '风险分：' + escapeHtml(item.risk) + '（' + escapeHtml(item.level || '') + '）<br>' +
          '语言：' + escapeHtml(item.language || '') + '<br>' +
          '估算圈复杂度：' + fmt(item.complexity) + ' · 函数 ' + fmt(item.function_count) + ' 个<br>' +
          '最长函数：' + fmt(item.max_function_lines) + ' 行 · 代码行：' + fmt(item.lines_code) + '<br>' +
          '扇入 / 扇出：' + fmt(item.fan_in) + ' / ' + fmt(item.fan_out) +
          ((item.smells && item.smells.length)
            ? '<br><span class="tip-dim">' + escapeHtml(item.smells.join('；')) + '</span>'
            : '');
      });
      root.appendChild(circle);
    });

    var top = list.slice().sort(function (a, b) {
      return (Number(b.risk) || 0) - (Number(a.risk) || 0);
    }).slice(0, 5);
    top.forEach(function (item) {
      var label = svgEl('text', {
        x: scaleX(item.lines_code) + radiusOf(item) + 4,
        y: scaleY(item.complexity) + 3,
        'font-size': 10,
        fill: colors.text,
        style: 'pointer-events:none'
      });
      label.textContent = truncateText(item.name || item.file || '', 18);
      root.appendChild(label);
    });

    env.stage.appendChild(root);
  }

  // ---------------------------------------------------------------- 力导向依赖图
  function graph(container, nodes, links, options) {
    var opts = options || {};
    var env = prep(container);
    if (!nodes || !nodes.length) {
      emptyHint(container, '未发现仓库内部依赖（相对 import / require / #include）');
      return;
    }
    var colors = theme();

    // 语言图例先占位，canvas 用剩余高度计算分辨率
    var langCount = {};
    nodes.forEach(function (node) {
      var lang = node.language || '其他';
      langCount[lang] = (langCount[lang] || 0) + 1;
    });
    var langs = Object.keys(langCount).sort(function (a, b) {
      return langCount[b] - langCount[a];
    });
    var legend = document.createElement('div');
    legend.className = 'mini-legend';
    langs.slice(0, 8).forEach(function (lang) {
      var chip = document.createElement('span');
      var sw = document.createElement('span');
      sw.className = 'sw';
      sw.style.background = languageColor(lang);
      chip.appendChild(sw);
      chip.appendChild(document.createTextNode(lang + ' · ' + langCount[lang]));
      legend.appendChild(chip);
    });
    container.appendChild(legend);

    var cw = Math.max(320, env.stage.clientWidth || env.w);
    var ch = Math.max(260, env.stage.clientHeight || env.h);

    var canvas = document.createElement('canvas');
    canvas.className = 'dep-canvas';
    env.stage.appendChild(canvas);
    var dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(cw * dpr);
    canvas.height = Math.round(ch * dpr);
    var ctx = canvas.getContext('2d');

    var indexOf = new Map();
    nodes.forEach(function (node, i) { indexOf.set(node.id, i); });

    function hash(str) {
      var h = 2166136261;
      for (var i = 0; i < str.length; i += 1) {
        h ^= str.charCodeAt(i);
        h = Math.imul(h, 16777619);
      }
      return ((h >>> 0) % 100000) / 100000;
    }

    var maxDegree = Math.max(1, nodes.reduce(function (max, node) {
      return Math.max(max, Number(node.degree) || 0);
    }, 0));

    function radiusOf(node) {
      return 4 + 9 * Math.sqrt((Number(node.degree) || 0) / maxDegree);
    }

    var positions = nodes.map(function (node, i) {
      var t = hash(node.id + '|a');
      var angle = t * Math.PI * 2;
      var spread = Math.min(cw, ch) * 0.36 * (0.3 + 0.7 * hash(node.id + '|r'));
      return {
        x: cw / 2 + spread * Math.cos(angle),
        y: ch / 2 + spread * Math.sin(angle),
        vx: 0,
        vy: 0
      };
    });

    var edges = (links || []).map(function (link) {
      return {
        s: indexOf.get(link.source),
        t: indexOf.get(link.target),
        kind: link.kind || 'import',
        cycle: !!link.cycle
      };
    }).filter(function (edge) { return edge.s != null && edge.t != null; });

    // 确定性力导向布局（一次性同步计算，保证同一仓库每次渲染布局稳定）
    (function simulate() {
      var n = nodes.length;
      var iterations = n > 250 ? 90 : (n > 120 ? 130 : 200);
      var ideal = Math.sqrt(cw * ch / Math.max(n, 1));
      for (var iter = 0; iter < iterations; iter += 1) {
        var alpha = 1 - iter / iterations;
        for (var i = 0; i < n; i += 1) {
          var a = positions[i];
          for (var j = i + 1; j < n; j += 1) {
            var b = positions[j];
            var dx = a.x - b.x;
            var dy = a.y - b.y;
            var d2 = dx * dx + dy * dy;
            if (d2 < 0.01) {
              dx = 0.3 + 0.001 * (i - j);
              dy = 0.17 + 0.001 * (j - i);
              d2 = dx * dx + dy * dy;
            }
            var d = Math.sqrt(d2);
            var force = (ideal * ideal) / d2 * 0.55;
            var fx = dx / d * force;
            var fy = dy / d * force;
            a.vx += fx * alpha;
            a.vy += fy * alpha;
            b.vx -= fx * alpha;
            b.vy -= fy * alpha;
          }
        }
        for (var e = 0; e < edges.length; e += 1) {
          var edge = edges[e];
          var pa = positions[edge.s];
          var pb = positions[edge.t];
          var ex = pb.x - pa.x;
          var ey = pb.y - pa.y;
          var ed = Math.sqrt(ex * ex + ey * ey) || 0.01;
          var target = clamp(ideal * 0.55, 46, 170);
          var k = (ed - target) * 0.02 * alpha;
          var kx = ex / ed * k;
          var ky = ey / ed * k;
          pa.vx += kx;
          pa.vy += ky;
          pb.vx -= kx;
          pb.vy -= ky;
        }
        for (var p = 0; p < n; p += 1) {
          var pos = positions[p];
          pos.vx += (cw / 2 - pos.x) * 0.002 * alpha;
          pos.vy += (ch / 2 - pos.y) * 0.002 * alpha;
          pos.vx *= 0.82;
          pos.vy *= 0.82;
          pos.x = clamp(pos.x + clamp(pos.vx, -30, 30), 26, cw - 26);
          pos.y = clamp(pos.y + clamp(pos.vy, -30, 30), 26, ch - 26);
        }
      }
    })();

    var adjacency = new Map();
    edges.forEach(function (edge) {
      var src = nodes[edge.s].id;
      var dst = nodes[edge.t].id;
      if (!adjacency.has(src)) adjacency.set(src, new Set());
      if (!adjacency.has(dst)) adjacency.set(dst, new Set());
      adjacency.get(src).add(dst);
      adjacency.get(dst).add(src);
    });

    var hubMode = opts.hubMode || 'all';
    var hubSet = opts.hubSet || null;
    var matchSet = opts.matchSet || null;

    var view = { x: 0, y: 0, k: 1 };
    var hoverIndex = -1;
    var focusId = null;
    var dragIndex = -1;
    var panning = null;
    var moved = false;

    function isActive(i) {
      var node = nodes[i];
      if (hubMode !== 'all' && hubSet && !hubSet.has(node.id)) return false;
      if (matchSet && !matchSet.has(node.id)) return false;
      if (focusId) {
        if (node.id === focusId) return true;
        var near = adjacency.get(focusId);
        return !!(near && near.has(node.id));
      }
      return true;
    }

    function worldOf(mx, my) {
      return { x: (mx - view.x) / view.k, y: (my - view.y) / view.k };
    }

    function nodeAt(mx, my) {
      var p = worldOf(mx, my);
      var best = -1;
      var bestDist = Infinity;
      for (var i = 0; i < nodes.length; i += 1) {
        if (!isActive(i) && !matchSet) {
          // 被模式过滤的节点不可悬停（但有关键字过滤时仍允许精确命中）
        }
        var dx = positions[i].x - p.x;
        var dy = positions[i].y - p.y;
        var dist2 = dx * dx + dy * dy;
        var r = radiusOf(nodes[i]) + 5;
        if (dist2 <= r * r && dist2 < bestDist) {
          best = i;
          bestDist = dist2;
        }
      }
      return best;
    }

    function draw() {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cw, ch);
      ctx.save();
      ctx.translate(view.x, view.y);
      ctx.scale(view.k, view.k);

      edges.forEach(function (edge) {
        var a = positions[edge.s];
        var b = positions[edge.t];
        var active = isActive(edge.s) && isActive(edge.t);
        var hot = hoverIndex >= 0 && (hoverIndex === edge.s || hoverIndex === edge.t);
        var edgeAlpha = hot ? 0.9 : (active ? (edge.cycle ? 0.75 : 0.42) : 0.06);
        var dx = b.x - a.x;
        var dy = b.y - a.y;
        var len = Math.sqrt(dx * dx + dy * dy) || 1;
        var ux = dx / len;
        var uy = dy / len;
        var rA = radiusOf(nodes[edge.s]) + 1.5;
        var rB = radiusOf(nodes[edge.t]) + 4;
        var sx = a.x + ux * rA;
        var sy = a.y + uy * rA;
        var tx = b.x - ux * rB;
        var ty = b.y - uy * rB;

        var rgb = edge.cycle ? colors.cycle : (hot ? colors.edgeHot : colors.edge);
        ctx.strokeStyle = 'rgba(' + rgb + ', ' + edgeAlpha + ')';
        ctx.lineWidth = hot ? 1.8 : (edge.cycle ? 1.6 : 1);
        ctx.beginPath();
        ctx.moveTo(sx, sy);
        ctx.lineTo(tx, ty);
        ctx.stroke();

        // 箭头
        ctx.fillStyle = 'rgba(' + rgb + ', ' + edgeAlpha + ')';
        ctx.beginPath();
        ctx.moveTo(tx + ux * 6, ty + uy * 6);
        ctx.lineTo(tx - uy * 3 + ux * 1, ty + ux * 3 + uy * 1);
        ctx.lineTo(tx + uy * 3 + ux * 1, ty - ux * 3 + uy * 1);
        ctx.closePath();
        ctx.fill();
      });

      for (var i = 0; i < nodes.length; i += 1) {
        var node = nodes[i];
        var pos = positions[i];
        var radius = radiusOf(node);
        var active = isActive(i);
        ctx.globalAlpha = active ? 1 : 0.14;
        ctx.beginPath();
        ctx.arc(pos.x, pos.y, radius, 0, Math.PI * 2);
        ctx.fillStyle = languageColor(node.language);
        ctx.fill();
        ctx.lineWidth = hoverIndex === i || focusId === node.id ? 2 : 1;
        ctx.strokeStyle = hoverIndex === i ? colors.hover : colors.nodeStroke;
        ctx.stroke();

        if (node.in_cycle) {
          ctx.beginPath();
          ctx.arc(pos.x, pos.y, radius + 3, 0, Math.PI * 2);
          ctx.strokeStyle = 'rgba(' + colors.cycle + ', ' + (active ? 0.9 : 0.25) + ')';
          ctx.lineWidth = 1.6;
          ctx.stroke();
        }

        var showLabel = active && (
          nodes.length <= 60 ||
          (Number(node.degree) || 0) >= maxDegree * 0.5 ||
          view.k > 1.35 ||
          (hubMode !== 'all' && hubSet && hubSet.has(node.id)) ||
          (matchSet && matchSet.has(node.id)) ||
          focusId === node.id
        );
        if (showLabel) {
          ctx.fillStyle = colors.label;
          ctx.font = '10px -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif';
          var maxChars = Math.max(6, Math.floor(160 / (6 * view.k)));
          ctx.fillText(truncateText(node.name, maxChars), pos.x + radius + 3, pos.y + 3);
        }
        ctx.globalAlpha = 1;
      }
      ctx.restore();
    }

    function localPoint(event) {
      var rect = canvas.getBoundingClientRect();
      return {
        x: event.clientX - rect.left,
        y: event.clientY - rect.top
      };
    }

    canvas.addEventListener('mousemove', function (event) {
      var p = localPoint(event);
      if (dragIndex >= 0) {
        var world = worldOf(p.x, p.y);
        positions[dragIndex].x = clamp(world.x, 20, cw - 20);
        positions[dragIndex].y = clamp(world.y, 20, ch - 20);
        moved = true;
        draw();
        return;
      }
      if (panning) {
        view.x = panning.viewX + (p.x - panning.startX);
        view.y = panning.viewY + (p.y - panning.startY);
        draw();
        return;
      }
      var idx = nodeAt(p.x, p.y);
      if (idx !== hoverIndex) {
        hoverIndex = idx;
        draw();
      }
      canvas.classList.toggle('pointing', idx >= 0);
      var tip = env.tip;
      if (idx >= 0) {
        var node = nodes[idx];
        tip.innerHTML = '<b>' + escapeHtml(node.id) + '</b><br>' +
          '语言：' + escapeHtml(node.language || '') + '<br>' +
          '入度（被引用）：' + fmt(node.in_degree) + '<br>' +
          '出度（引用）：' + fmt(node.out_degree) + '<br>' +
          '总行数：' + fmt(node.lines) +
          (node.in_cycle ? '<br><span class="tip-dim">处于循环依赖环中</span>' : '') +
          (node.is_god ? '<br><span class="tip-dim">上帝文件（高扇入 / 高扇出）</span>' : '') +
          '<br><span class="tip-dim">点击节点聚焦相邻依赖，双击画布重置视图</span>';
        tip.style.display = 'block';
        moveTip(container, tip, event);
      } else {
        tip.style.display = 'none';
      }
    });

    canvas.addEventListener('mousedown', function (event) {
      event.preventDefault();
      var p = localPoint(event);
      var idx = nodeAt(p.x, p.y);
      moved = false;
      if (idx >= 0) {
        dragIndex = idx;
      } else {
        panning = { startX: p.x, startY: p.y, viewX: view.x, viewY: view.y };
        canvas.classList.add('grabbing');
      }
    });

    // 每次重绘都会注册全局 mouseup，这里先摘掉上一次的处理函数，避免监听器堆积
    if (container.__riMouseUp) {
      window.removeEventListener('mouseup', container.__riMouseUp);
    }
    window.addEventListener('mouseup', onGlobalMouseUp);
    container.__riMouseUp = onGlobalMouseUp;
    function onGlobalMouseUp() {
      if (dragIndex < 0 && !panning) return;
      dragIndex = -1;
      panning = null;
      canvas.classList.remove('grabbing');
      draw();
    }

    canvas.addEventListener('click', function (event) {
      if (moved) { moved = false; return; }
      var p = localPoint(event);
      var idx = nodeAt(p.x, p.y);
      focusId = idx >= 0 ? (focusId === nodes[idx].id ? null : nodes[idx].id) : null;
      draw();
    });

    canvas.addEventListener('dblclick', function () {
      view = { x: 0, y: 0, k: 1 };
      focusId = null;
      draw();
    });

    canvas.addEventListener('mouseleave', function () {
      hoverIndex = -1;
      env.tip.style.display = 'none';
      draw();
    });

    canvas.addEventListener('wheel', function (event) {
      event.preventDefault();
      var p = localPoint(event);
      var factor = Math.exp(-event.deltaY * 0.0012);
      var nextK = clamp(view.k * factor, 0.4, 3.5);
      view.x = p.x - (p.x - view.x) * (nextK / view.k);
      view.y = p.y - (p.y - view.y) * (nextK / view.k);
      view.k = nextK;
      draw();
    }, { passive: false });

    draw();
  }

  window.Charts = {
    radar: radar,
    treemap: treemap,
    sunburst: sunburst,
    donut: donut,
    hbar: hbar,
    hotspot: hotspot,
    graph: graph,
    palette: PALETTE,
    languageColor: languageColor,
    isDarkTheme: isDarkTheme
  };
})();
