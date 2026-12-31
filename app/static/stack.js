// Adds cards without leaving the page, so a phone's keyboard stays open between them. The page also works without this.
const stack = document.getElementById('stack'), number = document.getElementById('number');
let busy = false;

function say(text) {
  const note = document.createElement('p');
  note.className = 'alert';
  note.textContent = text;
  document.getElementById('more').replaceChildren(note);
}

// Sends something, then shows the parts of the new page that changed.
async function send(address, options, then) {
  if (busy) return;
  busy = true;
  try {
    let reply = await fetch(address, options), page = new DOMParser().parseFromString(await reply.text(), 'text/html');
    if (reply.url.includes('/login')) { location.reload(); return; }
    if (then) {   // a photo or an undo, which answer with a page about something else
      if (!reply.ok) { say(page.querySelector('.alert')?.textContent || 'That didn\'t work. Try again.'); return; }
      page = new DOMParser().parseFromString(await (await fetch(then)).text(), 'text/html');
    }
    if (!page.getElementById('stack')) { say(page.querySelector('main')?.textContent.trim() || 'That didn\'t work. Try again.'); return; }
    if (!then) number.value = page.getElementById('number').value;
    for (const part of then ? ['done'] : ['more', 'done']) document.getElementById(part).replaceWith(page.getElementById(part));
    if (!then || options.undo) (document.querySelector('#more [data-focus]') || number).focus();
  } catch {
    say('Couldn\'t reach the app. Check your connection and try again.');
  } finally {
    busy = false;
  }
}

document.addEventListener('submit', event => {
  const form = event.target;
  if (form === stack) {
    event.preventDefault();
    if (!event.submitter?.name && !document.querySelector('#more input:not([type=hidden])')) number.focus();   // before waiting, or a phone closes its keyboard
    send(form.action, { method: 'POST', body: new FormData(form, event.submitter) });
  } else if (form.matches('[data-undo]')) {
    event.preventDefault();
    send(form.action, { method: 'POST', undo: true }, stack.dataset.here);
  }
});

document.addEventListener('change', event => {
  const form = event.target.closest('[data-photo]');
  if (!form || !event.target.files.length) return;
  form.querySelector('span').textContent = 'Saving…';
  send(form.action, { method: 'POST', body: new FormData(form) }, stack.dataset.here);
});

// A question about one card doesn't apply once another is typed.
number.addEventListener('input', () => {
  if (document.querySelector('#more :is([name=again], [name=pick])')) document.getElementById('more').replaceChildren();
});
