// The visitor's provider, key and model live in this browser tab only (sessionStorage),
// and go to the server with the form they submit. The model field is for OpenRouter only.
const fields = ["provider", "api_key", "model"].map(id => document.getElementById(id));
const [provider, , model] = fields;
fields.forEach(f => { f.value = sessionStorage.getItem("pt_" + f.id) || f.value; });
if (!provider.value) provider.value = "anthropic";
const showModel = () => { document.getElementById("model-row").hidden = provider.value !== "openrouter"; };
provider.addEventListener("change", showModel);
showModel();
provider.form.addEventListener("submit", () => {
  fields.forEach(f => sessionStorage.setItem("pt_" + f.id, f.value));
  document.getElementById("go").disabled = true;
  document.getElementById("wait").hidden = false;
});
