const saved = localStorage.getItem("boostx-theme") || "dark";
document.documentElement.dataset.theme = saved;
const toggle = document.getElementById("themeToggle");
if (toggle) toggle.addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem("boostx-theme", next);
});
