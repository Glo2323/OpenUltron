/* Web Push handlers for the Ultron PWA. Loaded by the generated service worker. */
self.addEventListener('push', function (event) {
  var data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = { body: event.data ? event.data.text() : '' };
  }
  var title = String(data.title || 'Ultron').slice(0, 80);
  event.waitUntil(
    self.registration.showNotification(title, {
      body: String(data.body || '').slice(0, 240),
      tag: String(data.tag || 'ultron'),
      icon: '/pwa-192x192.png',
      badge: '/pwa-192x192.png',
      data: { url: String(data.url || '/ultron') },
    }),
  );
});

self.addEventListener('notificationclick', function (event) {
  event.notification.close();
  var raw = (event.notification.data && event.notification.data.url) || '/ultron';
  var url = new URL(raw, self.location.origin);
  url.search = '';
  url.hash = '';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (list) {
      for (var i = 0; i < list.length; i++) {
        var client = list[i];
        if (new URL(client.url).origin === url.origin && 'focus' in client) {
          if ('navigate' in client && new URL(client.url).pathname !== url.pathname) {
            client.navigate(url.href);
          }
          return client.focus();
        }
      }
      return self.clients.openWindow(url.href);
    }),
  );
});
