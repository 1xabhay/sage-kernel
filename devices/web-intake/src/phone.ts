// The owner's phone as a Home Screen web app (iOS gives Web Push only there, 16.4+): the manifest, its icon,
// the service worker that shows the urgent push, and the one page script, the "Turn on phone alerts" button.
// Static and public: none holds a secret, and a manifest is fetched without cookies.
// The page script subscribes, then posts the endpoint in a normal form with the CSRF token (no script
// network call, so CSP needs no connect-src). An empty push carries nothing to show, so the text is fixed.

const SW = `self.addEventListener("push", (e) =>
  e.waitUntil(self.registration.showNotification("Urgent ask", { body: "Someone needs you. Open Sage to see it." })));
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(clients.openWindow("/owner"));
});
`;

const APP = `const f = document.getElementById("alerts");
const note = document.getElementById("alerts-note");
f.querySelector("button").addEventListener("click", async () => {
  try {
    if (!("PushManager" in window)) throw new Error("no Web Push here. On iPhone, open Sage from the Home Screen");
    if ((await Notification.requestPermission()) !== "granted") throw new Error("notifications are not allowed");
    const reg = await navigator.serviceWorker.register("/owner/sw.js", { scope: "/owner/" });
    const w = reg.installing || reg.waiting;
    if (w) await new Promise((ok) => w.addEventListener("statechange", () => w.state === "activated" && ok()));
    const old = await reg.pushManager.getSubscription();
    if (old) await old.unsubscribe(); // it may hold an old VAPID key
    const key = Uint8Array.from(atob(f.dataset.key.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
    const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
    f.endpoint.value = sub.endpoint;
    f.submit();
  } catch (e) {
    note.textContent = "Could not turn on alerts: " + e.message;
  }
});
`;

const MANIFEST = JSON.stringify({
  name: "Sage", short_name: "Sage", id: "/owner", start_url: "/owner", scope: "/owner", display: "standalone",
  background_color: "#f5f5f7", theme_color: "#f5f5f7",
  icons: [{ src: "/owner/icon.png", sizes: "180x180", type: "image/png" }],
});

// A 180 x 180 blue square (the owner pages' button colour).
const ICON = Uint8Array.from(atob(
  "iVBORw0KGgoAAAANSUhEUgAAALQAAAC0CAIAAACyr5FlAAABR0lEQVR42u3SMQ0AAAzDsFIe5hEpgb37LBlBlGQWbhJgDsyBOTAH5sAcmANzYA7MAebAHJgDc2AOzIE5MAfmwBxgDsyBOTAH5sAcmANzYA7MAebAHJgDc2AOzIE5MAfmwByYA8yBOTAH5sAcmANzYA7MgTnAHJgDc2AOzIE5MAfmwByYA8yBOTAH5sAcmANzYA7MgTkwB5gDc2AOzIE5MAfmwByYA3OAOTAH5sAcmANzYA7MgTkwB5gDc2AOzIE5MAfmwByYA3NgDjAH5sAcmANzYA7MgTkwB+YAc2AOzIE5MAfmwByYA3NgDjAH5sAcmANzYA7MgTkwB+bAHGAOzIE5MAfmwByYA3NgDswB5sAcmANzYA7MgTkwB+bAHGAOzIE5MAfmwByYA3NgDsyBOcAcmANzYA7MgTkwB+bAHJgDzIE5MAdfCvO8IRmMYiJeAAAAAElFTkSuQmCC",
), (c) => c.charCodeAt(0));

const ASSETS: Record<string, [BodyInit, string]> = {
  "/owner/sw.js": [SW, "text/javascript; charset=utf-8"],
  "/owner/app.js": [APP, "text/javascript; charset=utf-8"],
  "/owner/manifest.webmanifest": [MANIFEST, "application/manifest+json"],
  "/owner/icon.png": [ICON, "image/png"],
};

export function phoneAsset(path: string): Response | null {
  if (!Object.hasOwn(ASSETS, path)) return null;
  const [body, type] = ASSETS[path];
  return new Response(body, {
    headers: {
      "content-type": type,
      "cache-control": "no-cache",
      "x-content-type-options": "nosniff",
      "content-security-policy": "default-src 'none'",
    },
  });
}
