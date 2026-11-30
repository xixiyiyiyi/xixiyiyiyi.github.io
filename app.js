(() => {
  "use strict";

  document.documentElement.classList.add("js");

  const revealElements = [...document.querySelectorAll(".reveal")];
  if ("IntersectionObserver" in window) {
    const revealObserver = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        entry.target.classList.add("is-visible");
        revealObserver.unobserve(entry.target);
      }
    }, { rootMargin: "0px 0px -7% 0px", threshold: 0.08 });
    revealElements.forEach((element) => revealObserver.observe(element));
  } else {
    revealElements.forEach((element) => element.classList.add("is-visible"));
  }

  const updateHeader = () => {
    document.body.classList.toggle("has-scrolled", window.scrollY > 20);
  };
  window.addEventListener("scroll", updateHeader, { passive: true });
  updateHeader();
})();
