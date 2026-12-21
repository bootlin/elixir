"use strict";

function showPopup(referencePopup, target) {
  let targetRect = target.getBoundingClientRect();
  let x = target.offsetLeft;
  let y = target.offsetTop + targetRect.height;

  referencePopup.style.visibility = "visible";
  referencePopup.style.display = "block";
  referencePopup.style.left = `${x}px`;
  referencePopup.style.top = `${y}px`;
  referencePopup.scrollTop = 0;
  referencePopup.scrollLeft = 0;

  let referenceRect = referencePopup.getBoundingClientRect();

  if((referenceRect.top + referenceRect.height) > window.innerHeight) {
    referencePopup.style.top = `${target.offsetTop - referenceRect.height}px`;
  }

  if((referenceRect.left + referenceRect.width) > window.innerWidth) {
    x -= ((referenceRect.left + referenceRect.width) - window.innerWidth);
    referencePopup.style.left = `${x}px`;
  }
}

function hidePopup(referencePopup) {
  referencePopup.style.visibility = "hidden";
  referencePopup.style.display = "none";
}

document.addEventListener("DOMContentLoaded", _ => {
  let referencePopup = document.getElementById("reference-popup");
  let loadingPopup = document.getElementById("loading-popup");
  var loadingTimer;
  var popupId = 0;
  var abortController;

  document.body.querySelectorAll(".ident").forEach(el => {
    el.addEventListener("click", async ev => {
      if (ev.ctrlKey || ev.metaKey || ev.shiftKey) {
        return;
      }
      ev.preventDefault();

      let currentPopupId = ++popupId;

      if(abortController !== undefined)
        abortController.abort();
      abortController = new AbortController();

      hidePopup(loadingPopup);
      clearTimeout(loadingTimer);
      loadingTimer = setTimeout(() => {
        showPopup(loadingPopup, ev.target);
      }, 200);

      function cancelLoadingPopup() {
        if (currentPopupId == popupId) {
          hidePopup(loadingPopup);
          clearTimeout(loadingTimer);
        }
      }

      try {
        // The page of the identifier, with only the symbols
        let response = await fetch(`${ev.target.href}?popup`,
          { signal: abortController.signal });
        if (!response.ok)
          throw new Error(`${response.url}: ${response.status}`);
        let result = await response.text();

        if(currentPopupId == popupId) {
          referencePopup.innerHTML = result;
          showPopup(referencePopup, ev.target);
        }
      } catch(e) {
        if(e.name !== "AbortError") {
          cancelLoadingPopup();
          throw e;
        }
      }

      cancelLoadingPopup();
    });
  });

  referencePopup.addEventListener("click", ev => ev.stopPropagation());

  document.body.addEventListener("click", _ => hidePopup(referencePopup));

  document.body.addEventListener("keydown", ev => {
    if (ev.key === "Escape") {
      hidePopup(referencePopup);
    }
  });
});
