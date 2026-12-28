/* Notifications for the web app on a phone. The generated service worker loads this file. */
self.addEventListener('push', (event) => {
  const { title, body, tag } = event.data ? event.data.json() : {};
  event.waitUntil(
    self.registration.showNotification(title || 'Ultron', { body, tag, icon: '/pwa-192x192.png', badge: '/pwa-192x192.png' }),
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  event.waitUntil(
    self.clients.matchAll({ type: 'window' }).then(([open]) => (open ? open.focus() : self.clients.openWindow('/ultron'))),
  );
});
