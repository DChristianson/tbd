// Google Analytics, on the published site only: the same stream as the
// owner's other GitHub Pages sites. A copy served from anywhere else (a local
// build, file://, a fork's own Pages) loads nothing and sends nothing.
//
// Consent defaults to denied, and the site has no banner that grants it. With
// analytics_storage denied, the tag sets no cookies and sends only cookieless
// pings: a page view with no id that ties visits together. The ad_* settings
// are denied too, and Google signals and ad personalization are off.
//
// What it sends is the page's address without its query or hash, its title,
// and what Google's tag collects about any visit (browser, screen, rough
// location from the IP address).
(function () {
  if (location.hostname !== 'dchristianson.github.io') return;
  const id = 'G-7PSQ7XN3RG';
  window.dataLayer = window.dataLayer || [];
  window.gtag = function () {
    window.dataLayer.push(arguments);
  };
  // The consent default has to be queued before 'js' and 'config'.
  window.gtag('consent', 'default', {
    ad_storage: 'denied',
    ad_user_data: 'denied',
    ad_personalization: 'denied',
    analytics_storage: 'denied',
  });
  window.gtag('js', new Date());
  window.gtag('config', id, {
    page_location: location.origin + location.pathname,
    allow_google_signals: false,
    allow_ad_personalization_signals: false,
  });
  const tag = document.createElement('script');
  tag.async = true;
  tag.src = 'https://www.googletagmanager.com/gtag/js?id=' + id;
  document.head.appendChild(tag);
})();
