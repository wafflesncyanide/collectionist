// Only on the page while it's waiting: checks whether the server has approved this computer, or how far a sync has got.
const check = document.getElementById('check');
setTimeout(() => check ? check.submit() : location.replace('/server'), check ? 4000 : 2000);
