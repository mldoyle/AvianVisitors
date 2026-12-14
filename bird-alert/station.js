'use strict';

// Loaded by the Nano listener before the upstream frontend initializes.
window.BirdAlertStation = true;
document.addEventListener('DOMContentLoaded', () => {
  const menu = document.getElementById('dd-items');
  const about = document.createElement('a');
  about.href = '#about';
  about.textContent = 'About Bird Alert';
  about.addEventListener('click', () => document.getElementById('menuBtn').click());
  menu.append(about);
  menu.classList.add('show');

  const note = document.createElement('p');
  note.className = 'station-note';
  note.textContent = 'Nano recordings · Unreviewed BirdNET suggestions';
  document.querySelector('.postcard-recordings .rec-table-head').before(note);
  document.querySelector('.rec-table-head span:nth-child(2)').textContent = 'Model score';
  document.querySelector('#about-modal .about-body').textContent =
    'The Nano records the sounds outside. BirdNET suggests species from those recordings. Select a bird to explore its postcard and listen to the original clip.';
});
