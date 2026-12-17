// Google Analytics tag (same stream as tiamat, vcs-lisp, pitfall-revizited and nice-catch).
// Only runs on the deployed GitHub Pages site, so local previews aren't tracked.
(function () {
    if (!location.hostname.endsWith('github.io')) return;
    const id = 'G-7PSQ7XN3RG';
    const tag = document.createElement('script');
    tag.async = true;
    tag.src = `https://www.googletagmanager.com/gtag/js?id=${id}`;
    document.head.appendChild(tag);
    window.dataLayer = window.dataLayer || [];
    window.gtag = function () { dataLayer.push(arguments); };
    gtag('js', new Date());
    gtag('config', id);
})();
