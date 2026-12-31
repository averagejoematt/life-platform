// The contact address on the v5 privacy page. Behaviour and reasons: www/src/islands/contact.js, whose copy this is.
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
