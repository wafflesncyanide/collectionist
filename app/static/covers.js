// Gets book covers one at a time, showing how far it is. Closing the page stops it, and it can carry on later.
const button = document.getElementById('get-covers'), progress = document.getElementById('covers-status');
const missing = document.getElementById('covers-missing'), wait = seconds => new Promise(done => setTimeout(done, seconds * 1000));
let after = 0, checked = 0, added = 0;

async function next() {
  const reply = await fetch(button.dataset.url, { method: 'POST', body: new URLSearchParams({ after }) });
  return reply.json();
}

function note(book) {
  const line = document.createElement('li'), link = document.createElement('a');
  link.href = `/items/${book.item}`;
  link.textContent = book.title;
  line.append(link, `: ${book.message}`);
  missing.append(line);
  missing.parentElement.hidden = false;
}

button.onclick = async () => {
  button.disabled = true;
  const covers = () => `${added} ${added === 1 ? 'cover' : 'covers'} added`;
  progress.textContent = 'Looking for covers. Keep this page open.';
  for (let failed = 0; ;) {
    const book = await next().catch(() => ({ problem: 'The connection was lost, or you were signed out.' }));
    if (book.finished) { progress.textContent = `Finished. ${covers()}.`; button.hidden = true; return; }
    if (book.problem) {
      if (++failed > 3) { progress.textContent = `Stopped. ${book.problem} ${covers()} so far.`; button.textContent = 'Carry on'; button.disabled = false; return; }
      progress.textContent = `${book.problem} Trying again in 30 seconds.`;
      await wait(30);
      continue;
    }
    failed = 0;
    after = book.item;
    checked++;
    if (book.added) added++;
    if (book.message) note(book);
    progress.textContent = `Checked ${checked} of ${checked + book.left}. ${covers()}. Keep this page open.`;
  }
};
