/* Orchid live viewer: the small browser-side helpers the Dash callbacks call (see viewer/app.py).
   Nothing here talks to the server: it tracks the Shift key, binds Esc and background clicks to the Clear button,
   closes the Appearance menu when you turn to something else, reports the plot width (for chip placement), and
   links hovering a marker with its row in the event log. */
(function () {
  if (window.orchidViewer) return;
  var shift = false, inited = false, overLog = false, lastPaused = null, lastWidth = null, lastWindow = null, lastPointClick = 0, bound = new WeakSet(), hoverRow = null;

  function isTextField(el) {
    if (!el) return false;
    if (el.tagName === 'TEXTAREA') return true;
    return el.tagName === 'INPUT' && ['text', 'search', 'number', 'email', 'url', 'password'].indexOf(el.type) >= 0;
  }

  // the Appearance menu is a <details>: it stays open until its summary is clicked again, so close it when a press
  // or the keyboard focus lands outside it, and on Esc (focus goes back to its summary)
  function closeMenus(target) {
    var open = document.querySelectorAll('details.lp-appearance[open]');
    for (var i = 0; i < open.length; i++) {
      if (!target || !open[i].contains(target)) open[i].open = false;
    }
    return open.length > 0;
  }

  function clearSelection() {
    var bar = document.getElementById('vev-selbar'), button = document.getElementById('vev-clear');
    if (button && bar && !bar.classList.contains('vev-hidden')) button.click();     // only when something is selected
  }

  function rowElement(id) {
    return document.getElementById(JSON.stringify({id: id, type: 'vev-row'}));
  }

  function highlight(id) {
    if (hoverRow) hoverRow.classList.remove('vev-row-hover');
    hoverRow = id === null ? null : rowElement(id);
    if (hoverRow) hoverRow.classList.add('vev-row-hover');
  }

  function eventsTrace(gd) {
    var data = gd.data || [];
    for (var i = 0; i < data.length; i++) if (data[i].name === 'events') return i;
    return -1;
  }

  function dropGuide(gd) {
    var shapes = (gd.layout && gd.layout.shapes) || [];
    var kept = shapes.filter(function (s) { return s.name !== 'hover-guide'; });
    if (kept.length !== shapes.length) window.Plotly.relayout(gd, {shapes: kept});
  }

  function showGuide(gd, x, color) {
    var shapes = ((gd.layout && gd.layout.shapes) || []).filter(function (s) { return s.name !== 'hover-guide'; });
    shapes.push({type: 'line', xref: 'x', yref: 'paper', x0: x, x1: x, y0: 0, y1: 1, name: 'hover-guide', layer: 'below',
                 line: {color: color, width: 1, dash: 'dash'}, opacity: 0.7});
    window.Plotly.relayout(gd, {shapes: shapes});
  }

  function bindGraph(gd) {
    gd.on('plotly_click', function () { lastPointClick = Date.now(); });
    gd.on('plotly_hover', function (d) {
      var p = d.points && d.points[0];
      if (!p || !p.data || p.data.name !== 'events') return;
      highlight(p.customdata);
      showGuide(gd, p.x, p.data.marker.color[p.pointNumber]);
    });
    gd.on('plotly_unhover', function () { highlight(null); dropGuide(gd); });
  }

  function rowHover(entering, event) {
    var row = event.target.closest && event.target.closest('.vev-row');
    if (!row || !row.id || !window.Plotly) return;
    var id;
    try { id = JSON.parse(row.id).id; } catch (e) { return; }
    var graphs = document.querySelectorAll('.js-plotly-plot');
    for (var g = 0; g < graphs.length; g++) {
      var gd = graphs[g], curve = eventsTrace(gd);
      if (curve < 0) continue;
      var ids = gd.data[curve].customdata || [], point = Array.prototype.indexOf.call(ids, id);
      if (point < 0) return;
      if (entering) window.Plotly.Fx.hover(gd, [{curveNumber: curve, pointNumber: point}]);
      else window.Plotly.Fx.unhover(gd);
      return;                                                                  // the top monitor plot is enough
    }
  }

  window.orchidViewer = {
    init: function () {
      if (inited) return '';
      inited = true;
      // Shift is written into the page's store as soon as it is known (a mouse press or a key), so the click that
      // follows already finds it there; a callback triggered by the click itself would run too late.
      var update = function (e) {
        shift = e.shiftKey;
        if (window.dash_clientside && window.dash_clientside.set_props) {
          window.dash_clientside.set_props('vev-mods', {data: {shift: shift}});
        }
      };
      document.addEventListener('keydown', update);
      document.addEventListener('keyup', update);
      // mouse events carry the modifier state too: more robust than key events (a keyup can be missed when the window loses focus)
      document.addEventListener('mousedown', update, true);
      document.addEventListener('click', update, true);
      document.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') return;
        var menu = document.querySelector('details.lp-appearance[open]');
        if (menu) {                                                    // Esc closes the menu first, nothing else
          menu.open = false;
          var summary = menu.querySelector('summary');
          if (summary && menu.contains(document.activeElement)) summary.focus();
          return;
        }
        if (!isTextField(document.activeElement)) clearSelection();
      });
      document.addEventListener('pointerdown', function (e) { closeMenus(e.target); }, true);
      document.addEventListener('focusin', function (e) { closeMenus(e.target); });
      // a click on empty plot area clears the selection: Plotly only reports clicks on points, so a click
      // inside a plot that has an event strip and did not hit a point (no plotly_click just before) is one
      document.addEventListener('click', function (e) {
        var graph = e.target.closest && e.target.closest('.js-plotly-plot');
        if (!graph || e.target.closest('.modebar') || eventsTrace(graph) < 0) return;
        if (Date.now() - lastPointClick > 80) clearSelection();
      });
      document.addEventListener('mouseover', function (e) {
        overLog = !!(e.target.closest && e.target.closest('.vev-rows'));
        rowHover(true, e);
      });
      document.addEventListener('mouseout', function (e) {
        var into = e.relatedTarget;
        overLog = !!(into && into.closest && into.closest('.vev-rows'));
        rowHover(false, e);
      });
      return '';
    },
    // true while the pointer is on the event log: the server then keeps the rows still instead of adding new ones
    paused: function () {
      if (overLog === lastPaused) return window.dash_clientside.no_update;
      lastPaused = overLog;
      return overLog;
    },
    windowWidth: function () {
      var width = window.innerWidth;
      if (width === lastWindow) return window.dash_clientside.no_update;
      lastWindow = width;
      return width;
    },
    plotWidth: function () {
      var graph = document.querySelector('.lp-graph');
      var width = graph ? Math.round(graph.clientWidth) : null;
      if (!width || width === lastWidth) return window.dash_clientside.no_update;
      lastWidth = width;
      return width;
    },
    bind: function () {
      var graphs = document.querySelectorAll('.js-plotly-plot');
      for (var i = 0; i < graphs.length; i++) {
        if (typeof graphs[i].on !== 'function' || bound.has(graphs[i])) continue;
        bound.add(graphs[i]);
        bindGraph(graphs[i]);
      }
    },
  };
})();
