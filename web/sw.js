// Bump with shell changes. Only public, immutable-by-session application files belong here.
const VERSION = "speakflow-shell-mic-20261209-6";
const PUBLIC_PATHS = [
  "/index.html",
  "/app.js",
  "/dictionary.js",
  "/podcast.js",
  "/host-film.mjs",
  "/host-performance.mjs",
  "/host-rig.mjs",
  "/listening.css",
  "/preparation.js",
  "/preparation.css",
  "/common.js",
  "/practice-home.js",
  "/starter-topics.js",
  "/records.js",
  "/settings.js",
  "/icons.js",
  "/styles.css",
  "/live.css",
  "/manifest.webmanifest",
  "/brand.svg",
  "/art/nautilus.webp",
  "/art/trattoria.webp",
  "/art/rail.webp",
  "/art/reading.webp",
  "/art/campus.webp",
  "/art/kyoto.webp",
  "/art/observatory.webp",
  "/art/voice-sky.webp",

  "/art/book.webp",
  "/art/leaf.webp",
  "/art/mountain.webp",
  "/art/sphere.webp",
  "/voice-figure.js",
  "/mic-permission.js",
  "/key-editor.js",
  "/live.js",
  "/rtc.mjs",
  "/native-mic.mjs",
  "/icon-192.png",
  "/icon-512.png",
  "/maskable-512.png",
];
self.addEventListener("message", (event) => {
  if (event.data === "speakflow:check-workspace" && event.ports[0]) {
    event.ports[0].postMessage("shared-workspace");
  }
});
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(VERSION)
      .then((c) => c.addAll(PUBLIC_PATHS.map(path => new Request(path, {cache: "reload"}))))
      .then(() => self.skipWaiting()),
  );
});
self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const k of await caches.keys())
        if (k.startsWith("speakflow-shell-") && k !== VERSION)
          await caches.delete(k);
      await self.clients.claim();
    })(),
  );
});
self.addEventListener("fetch", (event) => {
  const req = event.request,
    url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin) return;
  if (
    req.mode === "navigate" &&
    (url.pathname === "/" || url.pathname === "/index.html")
  ) {
    event.respondWith(fetch(req).catch(() => caches.match("/index.html")));
    return;
  }
  if (PUBLIC_PATHS.includes(url.pathname) && !url.search) {
    event.respondWith(
      caches.open(VERSION).then(async (c) => {
        return (await c.match(req)) || fetch(req);
      }),
    );
  }
});
