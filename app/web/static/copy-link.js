// ADR 0117 point 20, ADR 0118: copy the address of a new display link. <op-copy-link> wraps the
// server-rendered read-only field and a button that is `hidden` until this script runs. Without
// the script the field stays as it is and the address is copied by hand. The words arrive with the
// page (data-done, data-selected); the script has none of its own. When the browser refuses the
// clipboard (an insecure address, a denied permission) the field is selected instead and that is said.
class CopyLink extends HTMLElement {
  connectedCallback() {
    if (this.ready) return; // moved in the page: the one handler stays the only one
    const field = this.querySelector('[data-copy-source]');
    const button = this.querySelector('[data-copy-button]');
    const status = this.querySelector('[data-copy-status]');
    if (!field || !button || !status) return;
    this.ready = true;
    button.hidden = false;
    button.addEventListener('click', async () => {
      field.select();
      let said = this.dataset.selected || '';
      try {
        if (navigator.clipboard) {
          await navigator.clipboard.writeText(field.value);
          said = this.dataset.done || '';
        }
      } catch {
        // refused: the text stays selected and the sentence says how to copy it
      }
      status.textContent = '';
      window.setTimeout(() => {
        status.textContent = said; // textContent only: never markup
      }, 60);
    });
  }
}

if (!customElements.get('op-copy-link')) customElements.define('op-copy-link', CopyLink);
