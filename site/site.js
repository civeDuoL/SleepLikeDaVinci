const demo = document.querySelector("#demo");
const art = document.querySelector(".art");
demo.addEventListener("click", () => {
  demo.disabled = true;
  art.classList.add("waiting");
  demo.textContent = "等待回复…";
  setTimeout(() => {
    art.classList.remove("waiting");
    demo.textContent = "再演示一次　→";
    demo.disabled = false;
  }, 1200);
});
