// The shelf page: filters, arrow keys and "Pick for me".
const $ = id => document.getElementById(id);

/* ---------- Filters and sorting ---------- */
const tools = $('tools');
$('filterBtn').onclick = () => {
  $('filters').hidden = !$('filters').hidden;
  $('filterBtn').setAttribute('aria-expanded', !$('filters').hidden);
};
tools.sort.onchange = () => { tools.dir.disabled = true; tools.requestSubmit(); };   // each field has its own usual direction
tools.onsubmit = () => {   // keeps blank filters out of the address
  for (const box of tools.elements) if (box.name && !box.value) box.disabled = true;
};
window.addEventListener('pageshow', () => { for (const box of tools.elements) box.disabled = false; });

const tabs = document.querySelector('.shelves'), current = tabs.querySelector('[aria-current]');
tabs.scrollLeft = current.offsetLeft - tabs.offsetLeft - 16;   // on a phone, brings the open shelf into view

/* ---------- Arrow keys on the covers, tray and binder ---------- */
const covers = [...document.querySelectorAll('[data-arrows] a')];
function upOrDown(from, way) {   // the nearest one in the next row, going by where things are on the screen
  const place = c => c.getBoundingClientRect(), here = place(from);
  const away = c => [(place(c).top - here.top) * way, Math.abs(place(c).left - here.left)];
  return covers.filter(c => away(c)[0] > 5).sort((a, b) => Math.round(away(a)[0] - away(b)[0]) || away(a)[1] - away(b)[1])[0];
}
document.querySelector('[data-arrows]')?.addEventListener('keydown', e => {
  const at = covers.indexOf(e.target.closest('a'));
  if (at < 0) return;
  const to = { ArrowRight: () => covers[at + 1], ArrowLeft: () => covers[at - 1], ArrowDown: () => upOrDown(covers[at], 1),
    ArrowUp: () => upOrDown(covers[at], -1), Home: () => covers[0], End: () => covers.at(-1) }[e.key];
  if (!to) return;
  e.preventDefault();
  to()?.focus();
});

/* ---------- The record crate ---------- */
if ($('crate')) {
  const sleeves = [...$('crate').querySelectorAll('li')], slider = $('flipTo');
  let at = 0;
  const flip = to => {
    at = Math.max(0, Math.min(sleeves.length - 1, to));
    const inside = $('crate').contains(document.activeElement);
    sleeves.forEach((sleeve, n) => {
      const back = n - at;   // below 0 has been flipped past
      sleeve.style.setProperty('--d', Math.max(back, 0));
      sleeve.classList.toggle('past', back < 0);
      sleeve.hidden = back < -2 || back > 7;   // the rest aren't drawn, so their pictures aren't fetched yet
      sleeve.ariaHidden = back ? 'true' : null;
      sleeve.firstChild.tabIndex = back ? -1 : 0;
    });
    const front = sleeves[at].firstChild, label = $('crate').querySelector('.front p');
    label.firstChild.textContent = front.dataset.title;
    label.lastChild.textContent = front.dataset.by;
    slider.value = at;
    slider.setAttribute('aria-valuetext', `${at + 1} of ${sleeves.length}`);
    $('flipAt').textContent = `${at + 1} of ${sleeves.length}`;
    $('flipBack').setAttribute('aria-disabled', at === 0);
    $('flipOn').setAttribute('aria-disabled', at === sleeves.length - 1);
    if (inside) front.focus({ preventScroll: true });
  };
  $('flipBack').onclick = () => flip(at - 1);
  $('flipOn').onclick = () => flip(at + 1);
  slider.oninput = () => flip(+slider.value);
  $('crate').addEventListener('keydown', e => {
    const to = { ArrowRight: at + 1, ArrowUp: at + 1, ArrowLeft: at - 1, ArrowDown: at - 1, Home: 0, End: sleeves.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    flip(to);
  });
  let startX = null, swiped = false;
  $('crate').addEventListener('pointerdown', e => { startX = e.clientX; swiped = false; });
  window.addEventListener('pointerup', e => {
    const moved = startX === null ? 0 : e.clientX - startX;
    startX = null;
    if (Math.abs(moved) < 40) return;
    swiped = true;
    flip(at + (moved < 0 ? 1 : -1));
  });
  $('crate').addEventListener('dragstart', e => e.preventDefault());   // or the browser would drag the picture itself
  window.addEventListener('pointercancel', () => { startX = null; });
  $('crate').addEventListener('click', e => {   // the front one opens, and one further back comes to the front
    const n = sleeves.indexOf(e.target.closest('li'));
    if (n < 0 || (n === at && !swiped)) return;
    e.preventDefault();
    if (!swiped) flip(n);
  });
  window.addEventListener('pageshow', () => flip(+slider.value));   // the browser remembers the slider, so Back returns to the same one
}

/* ---------- Pick for me ---------- */
const picker = $('picker'), calm = matchMedia('(prefers-reduced-motion: reduce)');
let picked = null, timer = 0, round = 0;

async function ask(url, method = 'GET') {
  const reply = await fetch(url, { method });
  if (reply.redirected) { location.reload(); throw new Error('Signed out'); }   // the sign-in ran out
  if (!reply.ok) throw new Error('That didn\'t work. Try again.');
  return reply.json();
}
function ready(yes, again = yes) {
  $('go').setAttribute('aria-disabled', !yes);
  $('again').setAttribute('aria-disabled', !again);
}
function say(title, by) {
  $('result').firstChild.textContent = title;
  $('result').lastChild.textContent = by;
}
function sayPartner(partner) {   // the ink to go with a pen, or the pen to go with an ink
  $('partner').hidden = !partner;
  if (!partner) return;
  $('partner').firstChild.innerHTML = partner.cover;
  $('partner').querySelector('p b').textContent = `with ${partner.title}`;
  $('partner').querySelector('p span').textContent = partner.by;
}
async function spin() {
  const mine = ++round;   // so closing the window or picking again cancels this one
  ready(false); say('', ''); sayPartner();
  $('pickerTitle').textContent = 'Shuffling…';
  $('pickerTitle').focus();
  const address = new URLSearchParams(location.search);
  if (picked) address.set('skip', picked.id);
  if (picked?.partner) address.set('skip_partner', picked.partner.id);
  let answer;
  try {
    answer = await ask(`/collections/${$('pick').dataset.collection}/pick?${address}`);
  } catch (error) {
    if (mine !== round) return;
    $('pickerTitle').textContent = 'Nothing picked';
    say('', error.message); ready(false, true);
    return;
  }
  if (mine !== round) return;
  if (!answer.total) {   // everything showing is in use
    $('pickerTitle').textContent = 'Nothing to pick';
    say('', answer.message);
    $('reel').replaceChildren(); $('from').textContent = '';
    return;
  }
  picked = { ...answer.pick, partner: answer.partner, go: answer.go };
  $('from').textContent = answer.partner ? `From the ${answer.total} ready to use` : answer.total === 1 ? 'The only item showing' : `From the ${answer.total} items showing`;

  const quick = calm.matches || answer.total === 1;
  const strip = quick ? [picked] : [...answer.passing, picked, ...answer.passing.slice(0, 2)];
  const at = quick ? 0 : answer.passing.length, end = -(at * 220 + 110);   // each cover gets 220 pixels
  // Covers are drawn by the server, which has already made the titles safe.
  $('reel').innerHTML = `<div class="track" style="transform:translateX(${end}px)">${strip.map(c => `<div class="cell">${c.cover}</div>`).join('')}</div>`;
  const reveal = () => {
    if (mine !== round) return;
    $('reel').querySelectorAll('.cell')[at].classList.add('won');
    $('pickerTitle').textContent = picked.partner ? 'How about these two?' : 'How about this one?';
    say(picked.title, picked.by);
    sayPartner(picked.partner);
    ready(true, answer.again);
    ($('go').hidden ? $('again') : $('go')).focus();   // it's hidden if you can only look
  };
  if (quick) return reveal();
  $('reel').firstChild.animate([{ transform: 'translateX(-110px)' }, { transform: `translateX(${end}px)` }],
    { duration: 1500, easing: 'cubic-bezier(.12,.7,.2,1)' });
  timer = setTimeout(reveal, 1520);
}
const off = button => button.getAttribute('aria-disabled') === 'true';
$('pick').onclick = () => { picked = null; picker.showModal(); spin(); };
$('again').onclick = () => { if (!off($('again'))) spin(); };
$('go').onclick = async () => {
  if (off($('go'))) return;
  ready(false);
  try {
    const done = await ask(picked.go, 'POST');
    picker.close();
    $('pick').focus();
    toast(done.message, done.undo);
  } catch (error) { say(picked.title, error.message); ready(true); }
};
$('pickerClose').onclick = () => picker.close();
picker.onclose = () => { round++; clearTimeout(timer); };

let toastTimer = 0;
function toast(message, undoAt) {
  clearTimeout(toastTimer);
  const box = document.createElement('div');
  box.append(message);
  if (undoAt) {
    const undo = document.createElement('button');
    undo.textContent = 'Undo';
    undo.onclick = async () => {
      $('pick').focus();
      try { toast((await ask(undoAt, 'POST')).message); } catch (error) { toast(error.message); }
    };
    box.append(undo);
  }
  $('toast').replaceChildren(box);
  toastTimer = setTimeout(() => $('toast').replaceChildren(), undoAt ? 10000 : 4000);
}
