// 16 px stroke icons, 1.75 stroke, round caps. All use currentColor.

const svg = (body, fill = 'none', px = 16) =>
  `<svg class="ic" width="${px}" height="${px}" viewBox="0 0 16 16" fill="${fill}" stroke="currentColor" stroke-width="1.75" ` +
  `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;

// The same look on a 24 px grid (polish-07 icons, drawn on 24): stroke 2.4 there is about 1.6 px at 16.
const svg24 = (body, px = 16) =>
  `<svg class="ic" width="${px}" height="${px}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" ` +
  `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
const CAL = '<rect x="3.5" y="5" width="17" height="15" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>';

const STAR = '<path d="M8 1.9l1.85 3.75 4.13.6-2.99 2.92.7 4.12L8 11.35l-3.69 1.94.7-4.12L2.02 6.25l4.13-.6z"/>';

export const icons = {
  star: svg(STAR),
  starFilled: svg(STAR, 'currentColor'),
  folder: svg('<path d="M2 4.5c0-.6.4-1 1-1h3.2l1.4 1.5H13c.6 0 1 .4 1 1v6.5c0 .6-.4 1-1 1H3c-.6 0-1-.4-1-1z"/>'),
  drive: svg('<rect x="2" y="4" width="12" height="8" rx="1.5"/><path d="M8.5 9.25h3"/>'),          // a local root
  server: svg('<rect x="2.5" y="2.75" width="11" height="4.5" rx="1.25"/><rect x="2.5" y="8.75" width="11" height="4.5" rx="1.25"/>' +
    '<path d="M5 5h.01M5 11h.01"/>'),                                                                      // a NAS root
  chevDown: svg('<path d="M4.5 6.5L8 10l3.5-3.5"/>', 'none', 14),
  check: svg('<path d="M3.5 8.5l3 3 6-7"/>'),
  plus: svg('<path d="M8 3.5v9M3.5 8h9"/>'),
  x: svg('<path d="M5 5l6 6M11 5l-6 6"/>', 'none', 14),
  trash: svg('<path d="M2.75 4.25h10.5M6.25 4.25V3c0-.4.35-.75.75-.75h2c.4 0 .75.35.75.75v1.25M4.25 4.25l.6 8.4c.05.6.55 1.1 1.15 1.1h4c.6 0 1.1-.5 1.15-1.1l.6-8.4"/>'),
  alert: svg('<circle cx="8" cy="8" r="6"/><path d="M8 5v3.25M8 10.9h.01"/>', 'none', 13),
  search: svg('<circle cx="7" cy="7" r="4.25"/><path d="M10.2 10.2L13.5 13.5"/>'),
  copy: svg('<rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 5.5V3.5c0-.6-.4-1-1-1h-6c-.6 0-1 .4-1 1v6c0 .6.4 1 1 1h2"/>'),
  reveal: svg('<path d="M2 4.5c0-.6.4-1 1-1h3.2l1.4 1.5H13c.6 0 1 .4 1 1v6.5c0 .6-.4 1-1 1H3c-.6 0-1-.4-1-1z"/><path d="M6.5 9.5h4M9 7.5l2 2-2 2"/>'),
  chevron: svg('<path d="M6 4l4 4-4 4"/>'),
  sort: svg('<path d="M4.5 3v10M2.5 11l2 2 2-2M11.5 13V3M9.5 5l2-2 2 2"/>'),
  enter: svg('<path d="M13 3.5v4.5c0 .6-.4 1-1 1H4M6.5 6.5L4 9l2.5 2.5"/>'),
  code: svg('<path d="M5.5 4.5L2 8l3.5 3.5M10.5 4.5L14 8l-3.5 3.5M9 3L7 13"/>'),                   // Copy Python
  plot: svg('<path d="M2.5 2.5v11h11"/><path d="M4.75 10.5l2.75-3.25 2.25 2 3.5-4.75"/>'),           // Open in Plot
  link: svg('<path d="M6.75 9.25a2.6 2.6 0 0 0 3.7.15l2-2a2.6 2.6 0 0 0-3.7-3.7l-.9.9"/><path d="M9.25 6.75a2.6 2.6 0 0 0-3.7-.15l-2 2a2.6 2.6 0 0 0 3.7 3.7l.9-.9"/>'),
  unlink: svg('<path d="M9.4 4.1l.6-.6a2.6 2.6 0 0 1 3.7 3.7l-.9.9M6.6 11.9l-.6.6a2.6 2.6 0 0 1-3.7-3.7l.9-.9M3 3l10 10"/>'),
  crosshair: svg('<circle cx="8" cy="8" r="4.75"/><path d="M8 1.5v3M8 11.5v3M1.5 8h3M11.5 8h3"/>'),
  zoomReset: svg('<path d="M6 2.5H2.5V6M10 2.5h3.5V6M6 13.5H2.5V10M10 13.5h3.5V10"/>'),
  download: svg('<path d="M8 2.5v8M4.75 7.5L8 10.75l3.25-3.25M3 13.25h10"/>'),
  back: svg('<path d="M10 3.5L5.5 8l4.5 4.5"/>'),
  grip: svg('<path d="M6 4h.01M10 4h.01M6 8h.01M10 8h.01M6 12h.01M10 12h.01"/>', 'none', 14),
  more: svg('<path d="M3.5 8h.01M8 8h.01M12.5 8h.01"/>'),
  squiggle: '<svg class="ic" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 16c2.5 0 3-9 6-9s3.5 11 6.5 11 3.5-8 6.5-8"/></svg>',
  // Plot type glyphs (polish-01 X2), 20 px: the form's Plot type track and the plot list's tiles
  glyphLine: '<svg class="ic glyph" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 13.5c2 0 2.4-7 5-7s3 8.5 5.5 8.5 3-6 5.5-6"/></svg>',
  glyphCut: '<svg class="ic glyph" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="2.5" width="15" height="15" rx="3.5"/><path d="M2.5 10h15" stroke-dasharray="2 2.25"/></svg>',
  glyphMulti: '<svg class="ic glyph" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 7.5c2 0 2.4-4 5-4s3 5 5.5 5 3-3.5 5.5-3.5" opacity=".3"/><path d="M2 11.5c2 0 2.4-4 5-4s3 5 5.5 5 3-3.5 5.5-3.5" opacity=".6"/><path d="M2 15.5c2 0 2.4-4 5-4s3 5 5.5 5 3-3.5 5.5-3.5"/></svg>',
  glyphHeat: '<svg class="ic glyph" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="2.5" width="4.5" height="4.5" rx="1" fill="currentColor" stroke="none" opacity="0.3"/><rect x="7.75" y="2.5" width="4.5" height="4.5" rx="1" fill="currentColor" stroke="none" opacity="0.55"/><rect x="13.0" y="2.5" width="4.5" height="4.5" rx="1" fill="currentColor" stroke="none" opacity="0.85"/><rect x="2.5" y="7.75" width="4.5" height="4.5" rx="1" fill="currentColor" stroke="none" opacity="0.5"/><rect x="7.75" y="7.75" width="4.5" height="4.5" rx="1" fill="currentColor" stroke="none" opacity="1"/><rect x="13.0" y="7.75" width="4.5" height="4.5" rx="1" fill="currentColor" stroke="none" opacity="0.65"/><rect x="2.5" y="13.0" width="4.5" height="4.5" rx="1" fill="currentColor" stroke="none" opacity="0.2"/><rect x="7.75" y="13.0" width="4.5" height="4.5" rx="1" fill="currentColor" stroke="none" opacity="0.4"/><rect x="13.0" y="13.0" width="4.5" height="4.5" rx="1" fill="currentColor" stroke="none" opacity="0.75"/></svg>',
  dots: '<svg class="ic" width="24" height="24" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="15" r="1.9"/><circle cx="9" cy="9" r="1.9"/><circle cx="12.5" cy="16.5" r="1.9"/><circle cx="16" cy="8" r="1.9"/><circle cx="19.5" cy="13" r="1.9"/></svg>',
  resetAll: svg('<path d="M2.75 8a5.25 5.25 0 1 0 1.6-3.8M2.75 2.75v2.9h2.9"/>'),
  swap: svg('<path d="M5.25 13V3M2.9 5.35L5.25 3l2.35 2.35M10.75 3v10M8.4 10.65l2.35 2.35 2.35-2.35"/>'),
  // polish-07: the root card, places, days and fridges
  calendar: svg24(CAL),
  calendarSmall: svg24(CAL, 14),
  upDown: svg24('<path d="M8 9l4-4 4 4M8 15l4 4 4-4"/>'),
  fridge: svg24('<circle cx="12" cy="12" r="3"/><path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M5.6 18.4l2.8-2.8M15.6 8.4l2.8-2.8"/>'),
  fridgeSmall: svg24('<circle cx="12" cy="12" r="3"/><path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M5.6 18.4l2.8-2.8M15.6 8.4l2.8-2.8"/>', 12),
  treeChev: svg24('<path d="M9 6l6 6-6 6"/>', 14),
  monthPrev: svg24('<path d="M15 6l-6 6 6 6"/>'),
  monthNext: svg24('<path d="M9 6l6 6-6 6"/>'),
  eye: svg('<path d="M1.75 8s2.3-4.25 6.25-4.25S14.25 8 14.25 8 11.95 12.25 8 12.25 1.75 8 1.75 8z"/><circle cx="8" cy="8" r="1.75"/>'),
};
