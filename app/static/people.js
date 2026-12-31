// Copies a new link. If the browser won't allow it, the link is selected so it can be copied by hand.
const link = document.getElementById('newLink'), copy = document.getElementById('copyLink');
if (copy) copy.onclick = async () => {
  link.select();
  try { await navigator.clipboard.writeText(link.value); copy.textContent = 'Copied'; } catch { copy.textContent = 'Press Ctrl+C'; }
};
