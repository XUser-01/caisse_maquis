document.addEventListener("DOMContentLoaded", () => {
  const lines = document.querySelector("#ticket-lines");
  const add = document.querySelector("#add-line");
  const template = document.querySelector("#ticket-line-template");
  if (!lines || !add || !template) return;
  add.addEventListener("click", () => lines.append(template.content.cloneNode(true)));
  lines.addEventListener("click", (event) => {
    const button = event.target.closest(".remove-line");
    if (button && lines.children.length > 1) button.closest(".ticket-line").remove();
  });
  const form = document.querySelector("[data-ticket-form]");
  document.querySelector("[data-ticket-form-toggle]")?.addEventListener("click", () => form?.classList.toggle("ticket-form-collapsed"));
  document.querySelectorAll("[data-tab]").forEach((tab) => tab.addEventListener("click", () => {
    document.querySelectorAll("[data-tab]").forEach((item) => item.classList.toggle("is-active", item === tab));
    document.querySelectorAll("[data-tab-panel]").forEach((panel) => panel.classList.toggle("is-active", panel.dataset.tabPanel === tab.dataset.tab));
  }));
});
