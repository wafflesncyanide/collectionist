// "Choose for all of them" ticks one side everywhere, but deleting is always chosen one by one. Nothing is saved until the button at the end.
const all = document.getElementById('all');
if (all) {
  all.hidden = false;
  all.addEventListener('click', event => {
    const side = event.target.dataset.all;
    if (side === 'same') document.querySelectorAll('.decisions fieldset').forEach(set => set.querySelector('input[type=radio]').checked = true);   // the first choice
    else if (side) document.querySelectorAll(`.decisions fieldset:not([data-deleted]) input[value=${side}]`).forEach(input => input.checked = true);
  });
}
// Typing in the combined notes chooses them.
document.querySelectorAll('.decisions textarea').forEach(box => box.addEventListener('input', () => box.closest('.side').querySelector('input').checked = true));
