// The edit page for a shelf you fill yourself: finding items to tick, and changing the order.
const find = document.getElementById('find');
if (find) {
  const choices = [...document.querySelectorAll('.choose li')];
  find.oninput = () => {
    const words = find.value.trim().toLowerCase();
    for (const li of choices) li.hidden = !li.textContent.toLowerCase().includes(words);
  };
  find.onkeydown = e => { if (e.key === 'Enter') e.preventDefault(); };   // don't send the form while searching
}

const list = document.querySelector('.order'), moved = document.getElementById('moved');
if (list) {
  let saving = Promise.resolve();
  const save = li => {
    const form = new FormData();
    for (const row of list.children) form.append('item', row.dataset.item);
    const place = `${li.querySelector('b').textContent} is now ${[...list.children].indexOf(li) + 1} of ${list.children.length}.`;
    // One at a time, so the last move is always the one that's kept.
    saving = saving.then(() => fetch(`/shelves/${list.dataset.shelf}/order`, { method: 'POST', body: form }))
      .then(reply => { moved.textContent = reply.ok && !reply.redirected ? place : 'That move wasn\'t saved. Reload the page and try again.'; })
      .catch(() => { moved.textContent = 'That move wasn\'t saved. Check your connection and try again.'; });
  };

  list.addEventListener('keydown', e => {
    const li = e.target.closest('li'), up = e.key === 'ArrowUp';
    if (!e.target.matches('.handle') || !(up || e.key === 'ArrowDown')) return;
    e.preventDefault();
    const other = up ? li.previousElementSibling : li.nextElementSibling;
    if (!other) return;
    up ? li.after(other) : li.before(other);   // the held row stays put, so it keeps the focus
    li.scrollIntoView({ block: 'nearest' });
    save(li);
  });

  // Pointer events cover mouse, touch and pen alike.
  list.addEventListener('pointerdown', e => {
    if (!e.target.matches('.handle') || e.button) return;
    const handle = e.target, li = handle.closest('li'), before = [...list.children].indexOf(li);
    handle.setPointerCapture(e.pointerId);
    li.classList.add('dragging');
    handle.onpointermove = move => {
      const y = move.clientY, up = li.previousElementSibling, down = li.nextElementSibling;
      const middle = row => { const box = row.getBoundingClientRect(); return box.top + box.height / 2; };
      // Move the neighbour, not the row being held: moving that one would end the drag.
      if (up && y < middle(up)) li.after(up);
      else if (down && y > middle(down)) li.before(down);
      if (y < 60) scrollBy(0, -12); else if (y > innerHeight - 60) scrollBy(0, 12);
    };
    handle.onpointerup = handle.onpointercancel = () => {
      handle.onpointermove = handle.onpointerup = handle.onpointercancel = null;
      li.classList.remove('dragging');
      if ([...list.children].indexOf(li) !== before) save(li);
    };
  });
}
