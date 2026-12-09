// The visitor's provider, key and model live in this browser tab only (sessionStorage),
// and go to the server with the form they submit. The model field is for OpenRouter only.
const fields = ["provider", "api_key", "model"].map(id => document.getElementById(id));
const [provider, , model] = fields;
fields.forEach(f => { f.value = sessionStorage.getItem("pt_" + f.id) || f.value; });
if (!provider.value) provider.value = "anthropic";
const showModel = () => { document.getElementById("model-row").hidden = provider.value !== "openrouter"; };
provider.addEventListener("change", showModel);
showModel();

// The form is sent in the background, so the page stays usable while the model works;
// a spinner and a clock show it is running, and the reply replaces the page when it comes.
const form = provider.form, go = document.getElementById("go"), wait = document.getElementById("wait");
form.addEventListener("submit", async event => {
  event.preventDefault();
  fields.forEach(f => sessionStorage.setItem("pt_" + f.id, f.value));
  go.disabled = true;
  wait.hidden = false;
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
