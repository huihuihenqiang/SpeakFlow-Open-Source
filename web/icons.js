const paths = {
  video: '<rect x="3" y="4.5" width="18" height="15" rx="3"/><path d="m10 9 5 3-5 3z"/>',
  skipBack: '<path d="M9 2 5 6l4 3M5 6h7a8 8 0 1 1-7.3 11.2"/><path d="m8.5 12 1.5-.8V17"/><rect x="13" y="11.2" width="3.6" height="5.8" rx="1.8"/>',
  skipAhead: '<path d="m15 2 4 4-4 3m4-3h-7a8 8 0 1 0 7.3 11.2"/><path d="m8.5 12 1.5-.8V17"/><rect x="13" y="11.2" width="3.6" height="5.8" rx="1.8"/>',
  home: '<path d="m3.5 10 7-6.4a2.2 2.2 0 0 1 3 0l7 6.4V19a1.5 1.5 0 0 1-1.5 1.5h-4.5V15a1 1 0 0 0-1-1h-3a1 1 0 0 0-1 1v5.5H5A1.5 1.5 0 0 1 3.5 19z"/>',
  compass:
    '<circle cx="12" cy="12" r="9"/><path d="m16 8-2.7 5.3L8 16l2.7-5.3z"/>',
  up: '<path d="m6 12 6-6 6 6m-12 6 6-6 6 6"/>',
  sliders:
    '<path d="M3 7h7m5 0h6M3 17h12m4 0h2"/><circle cx="12" cy="7" r="2.5"/><circle cx="16" cy="17" r="2.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  today:
    '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 11h18m-14 4h3"/>',
  library: '<path d="M4 4h4v16H4zm7 0h4v16h-4zm5 2 3-1 4 14-3 1z"/>',
  history: '<path d="M3 10a9 9 0 1 1 1.7 7M3 4v6h6m3-3v5l3 2"/>',
  settings:
    '<path d="m9.6 3-.6 2.4-2 .9-2.3-.7-2 3.4L4.4 11v2l-1.7 2 2 3.4 2.4-.7 1.9.9.6 2.4h4.8l.6-2.4 2-.9 2.3.7 2-3.4-1.7-2v-2l1.7-2-2-3.4-2.4.7-1.9-.9-.6-2.4z"/><circle cx="12" cy="12" r="3"/>',
  arrow: '<path d="M4 12h15m-6-6 6 6-6 6"/>',
  back: '<path d="M20 12H5m6-6-6 6 6 6"/>',
  chevron: '<path d="m9 5 7 7-7 7"/>',
  mic: '<rect x="9" y="2.5" width="6" height="12" rx="3"/><path d="M5.5 10v1.5a6.5 6.5 0 0 0 13 0V10M12 18v3m-3 0h6"/>',
  cap: '<path d="m2 9 10-5 10 5-10 5zm4 3v5q6 4 12 0v-5m4-3v7"/>',
  spark:
    '<path d="m12 3 2 6 6 2-6 2-2 6-2-6-6-2 6-2zm7 12 1 2.7 2 1-2 1-1 2.3-1-2.3-2-1 2-1z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  level: '<path d="M5 18v-4m6 4V9m6 9V4"/>',
  star: '<path d="M12 3.4 14.8 9l6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.9 9.2 9z"/>',
  swap: '<path d="M4 8h15m-4-4 4 4-4 4M20 16H5m4-4-4 4 4 4"/>',
  book: '<path d="M12 6c-2-2-6-3-10-2v14c4-1 8 0 10 2 2-2 6-3 10-2V4c-4-1-8 0-10 2zm0 0v14"/>',
  pause: '<rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/>',
  play: '<path d="m8 5 11 7-11 7z"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  copy: '<rect x="7" y="7" width="13" height="14" rx="2"/><path d="M16 7V3H3v14h4"/>',
  headphone:
    '<path d="M3 14v-2a9 9 0 0 1 18 0v2"/><rect x="3" y="12" width="4" height="8" rx="2"/><rect x="17" y="12" width="4" height="8" rx="2"/>',
  key: '<circle cx="8" cy="12" r="4"/><path d="M12 12h9m-3 0v3"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.5"/>',
  x: '<path d="m6 6 12 12M18 6 6 18"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/>',
  eye: '<path d="M2 12q10-14 20 0-10 14-20 0z"/><circle cx="12" cy="12" r="3"/>',
  note: '<path d="M5 3h10l4 4v14H5zm10 0v5h4M8 12h8m-8 4h6"/>',
  lock: '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v3"/>',
  filter: '<path d="M3 6h18M6 12h12m-9 6h6"/>',
  search: '<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
  bookmark: '<path d="M6 3h12v18l-6-4-6 4z"/>',
  message: '<path d="M3 4h18v13H8l-5 4z"/>',
  retry: '<path d="M4 11a8 8 0 1 1 1 6M4 5v6h6"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13m-18-12h1m-1 6h1m-1 6h1"/>',
  home: '<path d="M3 11 12 3l9 8m-16-1v11h14V10m-9 11v-7h4v7"/>',
  plus: '<path d="M12 4v16M4 12h16"/>',
  trash: '<path d="M3 6h18M8 6V3h8v3m-11 0 1 15h12l1-15M10 9v9m4-9v9"/>',
  offline:
    '<path d="m3 3 18 18M2 8c2-1.5 4-2.5 6-3m5 0q5 0 9 3M5 12q3-2 7-2m5 1 2 1m-11 4q4-3 8 0"/><circle cx="12" cy="20" r=".6"/>',
  phone:
    '<rect x="6" y="2" width="12" height="20" rx="3"/><path d="M11 18h2"/>',
  logout: '<path d="M11 3H4v18h7m-1-9h11m-4-4 4 4-4 4"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 1v2m0 18v2M1 12h2m18 0h2M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2"/>',
};
export const icon = (name, cl = "") =>
  '<svg aria-hidden="true" focusable="false" class="icon ' +
  cl +
  '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">' +
  (paths[name] || "") +
  "</svg>";
