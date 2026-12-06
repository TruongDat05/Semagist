// An external script keeps the first paint compatible with Manifest V3 CSP.
(function () {
  try {
    var saved = localStorage.getItem('semagist_web_theme');
    if (saved === 'github') saved = 'dark';
    var resolved = saved === 'dark' || saved === 'light' ? saved : 'light';
    document.documentElement.dataset.theme = resolved;
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute(
        'content',
        resolved === 'dark' ? '#0f141c' : '#faf8f5'
      );
    }
  } catch (_) {
    document.documentElement.dataset.theme = 'light';
  }
})();
