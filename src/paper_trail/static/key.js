// The visitor's provider, key and model live in this browser tab only (sessionStorage),
// and go to the server with the form they submit. The model field is for OpenRouter and Gemini only.
const fields = ["provider", "api_key", "model"].map(id => document.getElementById(id));
const [provider, , model] = fields;
fields.forEach(f => { f.value = sessionStorage.getItem("pt_" + f.id) || f.value; });
if (!provider.value) provider.value = "anthropic";
// The model field shows for providers with a default model, with that model as its hint.
// Its list holds that provider's tested models.
const showModel = () => {
  const fallback = provider.selectedOptions[0].dataset.model;
  document.getElementById("model-row").hidden = !fallback;
  model.placeholder = fallback || "";
  model.setAttribute("list", "models-" + provider.value);
};
// A model typed for one provider means nothing to another.
provider.addEventListener("change", () => { model.value = ""; showModel(); });
showModel();

// The form is sent in the background, so the page stays usable while the model works;
// a spinner and a clock show it is running, and the reply replaces the page when it comes.
const form = provider.form, go = document.getElementById("go"), wait = document.getElementById("wait");
form.addEventListener("submit", async event => {
  event.preventDefault();
  fields.forEach(f => sessionStorage.setItem("pt_" + f.id, f.value));
  go.disabled = true;
  wait.hidden = false;
  // A visitor's first upload shows the wait in a popup; closing it puts it back in the form.
  const popup = document.getElementById("first-wait");
  if (popup && !localStorage.getItem("pt_waited")) {
    localStorage.setItem("pt_waited", "1");
    popup.querySelector(".slot").append(wait);
    popup.addEventListener("close", () => go.after(wait), { once: true });
    popup.showModal();
  }
  const clock = wait.querySelector(".clock"), start = Date.now();
  const tick = setInterval(() => { clock.textContent = Math.round((Date.now() - start) / 1000) + " s"; }, 1000);
  try {
    const reply = await fetch(form.action, { method: "POST", body: new FormData(form) });
    const page = await reply.text();
    clearInterval(tick);
    document.open();
    document.write(page);
    document.close();
    window.scrollTo(0, 0);
  } catch {
    clearInterval(tick);
    go.disabled = false;
    wait.querySelector("span:last-child").textContent = "Could not reach the server. Please try again.";
  }
});
