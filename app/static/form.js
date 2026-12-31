// Keeps each color picker and the text box beside it in step.
for (const picker of document.querySelectorAll('[data-for]')) {
  const box = document.querySelector(`[name=${picker.dataset.for}]`);
  picker.oninput = () => box.value = picker.value;
  box.oninput = () => { if (/^#[0-9a-f]{6}$/i.test(box.value)) picker.value = box.value; };
}

// Looks for a cover while you check the details. Nothing is saved until the form is sent.
const spot = document.getElementById('cover');
if (spot) fetch(spot.dataset.from).then(reply => reply.json()).then(found => {
  if (!found.place) { spot.textContent = `${found.message || 'No cover found.'} You can add your own photo below.`; return; }
  const picture = new Image(110, 110), label = document.createElement('label'), box = document.createElement('input');
  picture.src = found.picture;
  picture.alt = 'Cover from Cover Art Archive';
  Object.assign(box, { type: 'checkbox', name: 'cover', value: found.place, checked: !found.other_edition });
  label.className = 'check';
  label.append(box, found.other_edition ? 'Save this cover. It\'s from another edition, so check it matches yours' : 'Save this cover, from Cover Art Archive');
  spot.replaceChildren(picture, label);
}).catch(() => { spot.textContent = 'Couldn\'t look for a cover. You can add your own photo below.'; });
