/* Orchid live viewer: the small browser-side helpers the Dash callbacks call (see viewer/callbacks/browser.py).
   Nothing here talks to the server: it tracks the Shift key, binds Esc and background clicks to the Clear button,
   closes the Appearance menu when you turn to something else, counts the header's elapsed time once a second, lets
   the progress bar jump back (a new run) instead of sliding back, folds the rail's cards (remembered in this
   browser), opens the readout choice, reports the plot width (for chip placement), and links hovering a marker with
   its row in the event log. */
(function () {
  if (window.orchidViewer) return;
  var shift = false, inited = false, overLog = false, lastPaused = null, lastWidth = null, lastPointClick = 0, bound = new WeakSet(), hoverRow = null;

  function isTextField(el) {
    if (!el) return false;
    if (el.tagName === 'TEXTAREA') return true;
    return el.tagName === 'INPUT' && ['text', 'search', 'number', 'email', 'url', 'password'].indexOf(el.type) >= 0;
  }

  // the Appearance menu and the status panel are <details>: they stay open until their summary is clicked again, so
  // close them when a press or the keyboard focus lands outside them, and on Esc (focus goes back to the summary)
  var MENUS = 'details.lp-appearance[open], details.lp-status-details[open], details.lp-menu[open], details.lp-layout-menu[open]';

  function closeMenus(target) {
    var open = document.querySelectorAll(MENUS);
    for (var i = 0; i < open.length; i++) {
      if (!target || !open[i].contains(target)) open[i].open = false;
    }
    return open.length > 0;
  }

  // ── the elapsed clock ──
  // The server sends {start, end, now} in the span's data-clock (end: null while the run goes); the page shows the
  // time since start and moves it on exactly at each whole second, instead of whenever the next poll happens to land.
  var clock = {el: null, raw: null, data: null, offset: 0, timer: null, observer: null};

  function clockText(seconds) {
    seconds = Math.max(Math.floor(seconds), 0);
    var h = Math.floor(seconds / 3600), m = Math.floor(seconds % 3600 / 60), s = seconds % 60;
    var mm = (m < 10 ? '0' : '') + m, ss = (s < 10 ? '0' : '') + s;
    return h ? h + ':' + mm + ':' + ss : mm + ':' + ss;
  }

  function tickClock() {
    clearTimeout(clock.timer);
    var el = document.getElementById('lp-elapsed');
    if (el && el !== clock.el) {                         // the page (re)built the header: watch the new span
      if (clock.observer) clock.observer.disconnect();
      clock.el = el;
      clock.observer = new MutationObserver(tickClock);
      clock.observer.observe(el, {attributes: true, attributeFilter: ['data-clock']});
    }
    var raw = el ? el.getAttribute('data-clock') : null;
    if (raw !== clock.raw) {
      clock.raw = raw;
      try { clock.data = raw ? JSON.parse(raw) : null; } catch (e) { clock.data = null; }
      if (clock.data && clock.data.now) clock.offset = clock.data.now - Date.now() / 1000;
    }
    var d = clock.data, delay = 1000;
    if (el) {
      var text = '--:--';
      if (d && d.start !== null && d.start !== undefined) {
        var now = Date.now() / 1000 + clock.offset, end = (d.end === null || d.end === undefined) ? now : d.end;
        var seconds = end - d.start;
        text = clockText(seconds);
        if (end === now) delay = (1 - (seconds - Math.floor(seconds))) * 1000 + 15;   // just after the next whole second
      }
      if (el.textContent !== text) el.textContent = text;
    }
    clock.timer = setTimeout(tickClock, delay);
  }

  // ── the progress bar ──
  // It glides between polls (a linear transition in viewer.css); when it would go back (a new run starts) it jumps.
  var bar = {el: null, last: 0};

  function barScale(el) {
    var m = /scaleX\(([-0-9.e]+)\)/.exec(el.style.transform || '');
    return m ? parseFloat(m[1]) : 0;
  }

  function watchBar() {
    var el = document.getElementById('lp-progress-fill');
    if (!el || el === bar.el) return;
    bar.el = el;
    bar.last = barScale(el);
    new MutationObserver(function () {
      var now = barScale(el);
      if (now < bar.last - 1e-6) {
        el.style.transition = 'none';
        void el.offsetWidth;                                 // apply the new width at once, then animate again
        requestAnimationFrame(function () { requestAnimationFrame(function () { el.style.transition = ''; }); });
      }
      bar.last = now;
    }).observe(el, {attributes: true, attributeFilter: ['style']});
  }

  // ── Runs card: a keep indicator keeps the keyboard focus ──
  // Keeping or unkeeping rebuilds the list (the row moves between Live and Kept), which drops the focus; the new
  // button with the same id gets it back, when nothing else took it meanwhile.
  function keepRunFocus(e) {
    var btn = e.target.closest && e.target.closest('.ov-run-ind, .ov-run-overlay');
    var list = document.getElementById('lp-runs');
    if (!btn || !btn.id || !list) return;
    var id = btn.id;
    var observer = new MutationObserver(function () {
      var again = document.getElementById(id);
      if (!again || again === btn) return;
      observer.disconnect();
      if (!document.activeElement || document.activeElement === document.body) again.focus({preventScroll: true});
    });
    observer.observe(list, {childList: true, subtree: true});
    setTimeout(function () { observer.disconnect(); }, 4000);
  }

  // ── cards that fold (Events) ──
  // A card with data-card="<key>" folds when its title row (.lp-card-fold) is clicked: data-folded on the card hides
  // its body. The choice is kept in localStorage per card and applied whenever the card (re)appears.
  function store(key, value) {
    try { if (value === undefined) return window.localStorage.getItem(key); window.localStorage.setItem(key, value); }
    catch (e) { return null; }                                  // private windows and blocked storage: just do not remember
    return null;
  }

  function setFolded(card, folded) {
    if (folded) card.setAttribute('data-folded', 'true'); else card.removeAttribute('data-folded');
    var head = card.querySelector('.lp-card-fold');
    if (head) head.setAttribute('aria-expanded', folded ? 'false' : 'true');
  }

  function restoreCards() {
    var cards = document.querySelectorAll('[data-card]');
    for (var i = 0; i < cards.length; i++) {
      if (cards[i].__orchidRestored) continue;
      cards[i].__orchidRestored = true;
      var saved = store('orchid.card.' + cards[i].getAttribute('data-card'));
      if (saved === 'folded' || saved === 'open') setFolded(cards[i], saved === 'folded');
    }
  }

  // ── the plot grid fills the window ──
  // The layout's slot rows share the height left below the grid's top (--ov-avail, read by viewer.css), so a live run
  // can be watched without scrolling; plots beyond the slots go below, where the page scrolls.
  function fitGrid() {
    var grid = document.getElementById('lp-plots');
    if (!grid) return;
    var top = grid.getBoundingClientRect().top + window.scrollY;
    var pad = parseFloat(getComputedStyle(grid).getPropertyValue('--d-pad')) || 20;
    var avail = Math.max(window.innerHeight - top - pad, 360);
    if (grid.__orchidAvail !== avail) {
      grid.__orchidAvail = avail;
      grid.style.setProperty('--ov-avail', avail + 'px');
    }
  }

  // a card's title finds its row in the Plots list (where its ⋯ menu is): the row scrolls into view and is tinted
  // for a moment
  function showInList(card) {
    var key = card.id, rows = document.querySelectorAll('.ov-plotlist-row [data-target]'), row = null;
    for (var i = 0; i < rows.length; i++) if (rows[i].getAttribute('data-target') === key) row = rows[i].parentNode;
    if (!row) return;
    row.scrollIntoView({behavior: reduceMotion() ? 'auto' : 'smooth', block: 'nearest'});
    row.classList.add('ov-row-flash');
    setTimeout(function () { row.classList.remove('ov-row-flash'); }, 900);
  }

  // a plot's ⋯ menu opens downward unless that would run past the bottom of the sidebar (or the window): then upward
  function placeMenu(e) {
    var menu = e.target;
    if (!menu.classList || !menu.classList.contains('lp-menu') || !menu.open) return;
    menu.classList.remove('lp-menu-up');
    var panel = menu.querySelector('.lp-menu-panel'), box = menu.closest('#lp-left');
    if (!panel) return;
    var bottom = Math.min(window.innerHeight, box ? box.getBoundingClientRect().bottom : window.innerHeight);
    if (panel.getBoundingClientRect().bottom > bottom - 4) menu.classList.add('lp-menu-up');
  }

  // ── the scale menus of the plot form ──
  // Every change rebuilds the form, and its menus with it. After a scale is picked the menu's button gets the focus
  // back; after a checkbox is ticked the menu opens again with the focus where it was, unless it was closed meanwhile.
  function keepFormMenu(e) {
    var menu = e.target.closest && e.target.closest('details.lp-scale-menu'), form = document.getElementById('lp-builder');
    if (!menu || !form) return;
    var pick = e.type === 'click' && e.target.closest('.lp-scale-pick'), box = e.type === 'change' && e.target.closest('.lp-index');
    if (!pick && !box) return;
    if (pick) menu.querySelector('summary').focus();
    var id = menu.id, boxId = box ? box.id : null;
    var observer = new MutationObserver(function () {
      var again = document.getElementById(id);
      if (!again || again === menu) return;
      observer.disconnect();
      if (document.activeElement && document.activeElement !== document.body) return;        // the user is elsewhere
      if (pick) { again.querySelector('summary').focus({preventScroll: true}); return; }
      if (!menu.open) return;
      again.open = true;
      placeMenu({target: again});
      var input = document.getElementById(boxId);
      input = input && input.querySelector('input');
      if (input) input.focus({preventScroll: true});
    });
    observer.observe(form, {childList: true, subtree: true});
    setTimeout(function () { observer.disconnect(); }, 4000);
  }

  // the arrow keys move through an open scale menu, from its chosen scale; nothing is chosen until Enter or Space
  function moveInMenu(e) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    var menu = e.target.closest && e.target.closest('details.lp-scale-menu[open]');
    if (!menu) return;
    var items = Array.prototype.slice.call(menu.querySelectorAll('.lp-scale-pick:not(:disabled), .lp-index input'));
    if (!items.length) return;
    e.preventDefault();
    var at = items.indexOf(document.activeElement), step = e.key === 'ArrowDown' ? 1 : -1;
    var next = at < 0 ? menu.querySelector('.lp-scale-pick[aria-checked="true"]:not(:disabled)') || items[0]
      : items[(at + step + items.length) % items.length];
    next.focus();
  }

  function reduceMotion() {
    return window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  }

  function clickedCard(e) {
    var title = e.target.closest && e.target.closest('.ov-plot-title-btn');
    if (title) { showInList(title.closest('.ov-plot')); return; }
    var row = e.target.closest && e.target.closest('[data-target]');
    if (row) {                                              // a plot-list row: bring its card into view
      var target = document.getElementById(row.getAttribute('data-target'));
      if (target) {
        target.scrollIntoView({behavior: 'smooth', block: 'nearest'});
        target.classList.add('ov-plot-flash');
        setTimeout(function () { target.classList.remove('ov-plot-flash'); }, 900);
      }
      return;
    }
    var picked = e.target.closest && e.target.closest('.lp-menu-panel button, .lp-layout-grid button');
    if (picked) {                                           // a menu closes when something in it is picked
      var menu = picked.closest('details');
      if (menu) menu.open = false;
    }
    var head = e.target.closest && e.target.closest('.lp-card-fold');
    if (head) {
      var card = head.closest('[data-card]');
      var folded = !card.hasAttribute('data-folded');
      setFolded(card, folded);
      store('orchid.card.' + card.getAttribute('data-card'), folded ? 'folded' : 'open');
      return;
    }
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

  // A heatmap of a sweep that goes there and back has two x (or y) axes that meet at the turn, the second one mirrored
  // (figures.py _half_axes): zooming one half gives the other the same range. Plotly's "matches" would turn it around.
  function mirrorZoom(gd, data) {
    var update = {};
    (((gd.layout || {}).meta || {}).mirrored || []).forEach(function (letter) {
      [['axis', 'axis2'], ['axis2', 'axis']].forEach(function (pair) {
        var from = letter + pair[0], to = letter + pair[1];
        var set = function (axis) { return [axis + '.range', axis + '.range[0]', axis + '.autorange'].some(function (k) { return data[k] !== undefined; }); };
        if (!set(from) || set(to)) return;                                    // both given (also our own relayout): done
        if (data[from + '.autorange']) { update[to + '.autorange'] = true; return; }
        var span = data[from + '.range'] || [data[from + '.range[0]'], data[from + '.range[1]']];
        update[to + '.range[0]'] = span[1];
        update[to + '.range[1]'] = span[0];
      });
    });
    // with what the user changed: the kept zoom (zoom below) then sees all of it in one event
    if (Object.keys(update).length) window.Plotly.relayout(gd, Object.assign({}, data, update));
  }

  function bindGraph(gd) {
    gd.on('plotly_relayout', function (data) { mirrorZoom(gd, data || {}); });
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
      tickClock();
      watchBar();
      restoreCards();
      document.addEventListener('click', clickedCard);
      document.addEventListener('toggle', placeMenu, true);       // toggle does not bubble: listen while it goes down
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
        var menu = document.querySelector(MENUS);
        if (menu) {                                                    // Esc closes the menu first, nothing else
          menu.open = false;
          var summary = menu.querySelector('summary');
          if (summary && menu.contains(document.activeElement)) summary.focus();
          return;
        }
        if (!isTextField(document.activeElement)) clearSelection();
      });
      // Alt+1…9 picks a layout (the picker's buttons, in their order); not while typing
      document.addEventListener('keydown', function (e) {
        if (!e.altKey || e.ctrlKey || e.metaKey || isTextField(document.activeElement)) return;
        var m = /^Digit([1-9])$/.exec(e.code || '');
        if (!m) return;
        var item = document.querySelector('.lp-layout-grid [data-key="' + m[1] + '"]');
        if (item) { e.preventDefault(); item.click(); }
      });
      window.addEventListener('resize', fitGrid);
      document.addEventListener('pointerdown', function (e) { closeMenus(e.target); }, true);
      document.addEventListener('focusin', function (e) { closeMenus(e.target); });
      document.addEventListener('click', keepRunFocus, true);
      document.addEventListener('click', keepFormMenu);
      document.addEventListener('change', keepFormMenu);
      document.addEventListener('keydown', moveInMenu);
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
    plotWidth: function () {
      var graph = document.querySelector('.ov-figure');
      var width = graph ? Math.round(graph.clientWidth) : null;
      if (!width || width === lastWidth) return window.dash_clientside.no_update;
      lastWidth = width;
      return width;
    },
    // The user's zoom per plot ({"<uirevision>": {"xaxis": [a, b], "yaxis": [c, d]}}), kept from the graphs'
    // relayoutData. Dash's Graph re-plots with the zoomed layout right after a zoom, which makes Plotly forget it (its
    // uirevision bookkeeping sees the app "accept" the change), so the next data update would reset the axes; the server
    // puts these ranges into every figure it sends instead. A double-click (autorange) forgets them.
    zoom: function (relayouts, zoom) {
      var cc = window.dash_clientside.callback_context, out = Object.assign({}, zoom || {});
      var trig = cc.triggered && cc.triggered[0];
      if (!trig || !trig.value) return window.dash_clientside.no_update;
      var id;
      try { id = JSON.parse(trig.prop_id.split('.relayoutData')[0]); } catch (e) { return window.dash_clientside.no_update; }
      var gd = document.getElementById(JSON.stringify({index: id.index, type: 'lp-graph'})), plot = gd && gd.querySelector('.js-plotly-plot');
      var key = plot && plot._fullLayout && plot._fullLayout.uirevision;
      if (!key) return window.dash_clientside.no_update;
      var data = trig.value, entry = Object.assign({}, out[key] || {}), changed = false;
      ['xaxis', 'yaxis'].forEach(function (axis) {
        if (data[axis + '.autorange'] === true) { delete entry[axis]; changed = true; }
        var lo = data[axis + '.range[0]'], hi = data[axis + '.range[1]'], both = data[axis + '.range'];
        if (both) { lo = both[0]; hi = both[1]; }
        if (lo !== undefined && hi !== undefined) { entry[axis] = [lo, hi]; changed = true; }
      });
      if (!changed) return window.dash_clientside.no_update;
      if (Object.keys(entry).length) out[key] = entry; else delete out[key];
      return out;
    },
    bind: function () {
      watchBar();                                           // cheap: only does something when the bar is new
      restoreCards();                                       // likewise for cards
      fitGrid();
      var graphs = document.querySelectorAll('.js-plotly-plot');
      for (var i = 0; i < graphs.length; i++) {
        if (typeof graphs[i].on !== 'function' || bound.has(graphs[i])) continue;
        bound.add(graphs[i]);
        bindGraph(graphs[i]);
      }
    },
  };
})();
