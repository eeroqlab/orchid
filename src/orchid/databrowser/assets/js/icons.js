// 16 px stroke icons, 1.75 stroke, round caps. All use currentColor.

const svg = (body, fill = 'none', px = 16) =>
  `<svg class="ic" width="${px}" height="${px}" viewBox="0 0 16 16" fill="${fill}" stroke="currentColor" stroke-width="1.75" ` +
  `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;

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
  alert: svg('<circle cx="8" cy="8" r="6"/><path d="M8 5v3.25M8 10.9h.01"/>', 'none', 13),
  search: svg('<circle cx="7" cy="7" r="4.25"/><path d="M10.2 10.2L13.5 13.5"/>'),
  copy: svg('<rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 5.5V3.5c0-.6-.4-1-1-1h-6c-.6 0-1 .4-1 1v6c0 .6.4 1 1 1h2"/>'),
  reveal: svg('<path d="M2 4.5c0-.6.4-1 1-1h3.2l1.4 1.5H13c.6 0 1 .4 1 1v6.5c0 .6-.4 1-1 1H3c-.6 0-1-.4-1-1z"/><path d="M6.5 9.5h4M9 7.5l2 2-2 2"/>'),
  chevron: svg('<path d="M6 4l4 4-4 4"/>'),
  sort: svg('<path d="M4.5 3v10M2.5 11l2 2 2-2M11.5 13V3M9.5 5l2-2 2 2"/>'),
  enter: svg('<path d="M13 3.5v4.5c0 .6-.4 1-1 1H4M6.5 6.5L4 9l2.5 2.5"/>'),
  code: svg('<path d="M5.5 4.5L2 8l3.5 3.5M10.5 4.5L14 8l-3.5 3.5M9 3L7 13"/>'),                   // Copy Python
  plot: svg('<path d="M2.5 2.5v11h11"/><path d="M4.75 10.5l2.75-3.25 2.25 2 3.5-4.75"/>'),           // Open in Plot
  eye: svg('<path d="M1.75 8s2.3-4.25 6.25-4.25S14.25 8 14.25 8 11.95 12.25 8 12.25 1.75 8 1.75 8z"/><circle cx="8" cy="8" r="1.75"/>'),
};
