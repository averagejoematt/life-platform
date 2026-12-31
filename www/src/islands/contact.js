// The contact address on /privacy/policy/. The address is published nowhere as text: it is put together from its parts
// when a reader presses a button, so a harvester that reads the page, this file or the public repo finds no address and
// no mail link. scripts/check_contact_addresses.py holds that for the source and for the build.
// site/assets/js/contact_reveal.js is the same behaviour for the kept v5 copy of the page.
const MAILBOX = "matt";
const HOST = ["averagejoematt", "com"];

export const address = () => [MAILBOX, HOST.join(".")].join(String.fromCharCode(64));

export function reveal(button, doc = document) {
  const link = doc.createElement("a");
  link.href = ["mail", "to:"].join("") + address();
  link.textContent = address();
  button.replaceWith(link);
  link.focus();
  return link;
}

export function mount(doc = document) {
  for (const button of doc.querySelectorAll("[data-contact-reveal]")) {
    button.addEventListener("click", () => reveal(button, doc), { once: true });
  }
}

if (typeof document !== "undefined") mount();
