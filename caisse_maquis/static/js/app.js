/* VIGNERON — comportements communs à toutes les pages */
(() => {
  "use strict";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const reduitMouvement = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const formatF = (n) => `${Math.round(n).toLocaleString("fr-FR").replace(/\u00a0|\s/g, "\u202f")} F`;
  window.VG = { $, $$, formatF, reduitMouvement };

  /* ---------- Thème jour / nuit ---------- */
  $$("[data-theme-toggle]").forEach((bouton) => bouton.addEventListener("click", () => {
    const suivant = document.documentElement.dataset.theme === "jour" ? "nuit" : "jour";
    document.documentElement.dataset.theme = suivant;
    try { localStorage.setItem("theme", suivant); } catch (e) { /* stockage indisponible */ }
  }));

  /* ---------- Horloge en direct ---------- */
  const horloge = $("[data-clock]");
  if (horloge) {
    const maj = () => {
      const d = new Date();
      const h = String(d.getHours()).padStart(2, "0");
      const m = String(d.getMinutes()).padStart(2, "0");
      horloge.querySelector("strong").innerHTML = `${h}<span class="sep">:</span>${m}`;
      horloge.querySelector("small").textContent = d.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "short" });
    };
    maj();
    setInterval(maj, 15000);
  }

  /* ---------- « il y a … » ---------- */
  const ilYa = () => $$("[data-ago]").forEach((el) => {
    const date = new Date(el.dataset.ago.endsWith("Z") || /[+-]\d\d:\d\d$/.test(el.dataset.ago) ? el.dataset.ago : `${el.dataset.ago}Z`);
    const min = Math.max(0, Math.round((Date.now() - date) / 60000));
    el.textContent = min < 1 ? "à l’instant" : min < 60 ? `il y a ${min} min` : `il y a ${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")}`;
  });
  ilYa();
  setInterval(ilYa, 30000);

  /* ---------- Toasts ---------- */
  const fermerToast = (toast) => {
    if (!toast || toast.classList.contains("is-leaving")) return;
    toast.classList.add("is-leaving");
    toast.addEventListener("animationend", () => toast.remove(), { once: true });
  };
  $$(".toast").forEach((toast, i) => {
    toast.style.animationDelay = `${i * 120}ms`;
    const duree = parseFloat(getComputedStyle(toast).getPropertyValue("--duree")) * 1000 || 5000;
    let minuteur = setTimeout(() => fermerToast(toast), duree + i * 120);
    toast.addEventListener("mouseenter", () => { clearTimeout(minuteur); toast.style.setProperty("--duree", "999s"); });
    toast.addEventListener("mouseleave", () => { minuteur = setTimeout(() => fermerToast(toast), 2500); });
    toast.querySelector(".toast-close")?.addEventListener("click", () => fermerToast(toast));
  });
  window.VG.toast = (message, categorie = "info") => {
    const zone = $(".toasts");
    if (!zone) return;
    const toast = document.createElement("div");
    toast.className = `toast toast-${categorie === "impression" ? "info" : categorie}`;
    const svg = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
    const icones = { succes: '<circle cx="12" cy="12" r="10"/><path d="m8 12 3 3 5-6"/>', erreur: '<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>', info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>', impression: '<path d="M6 9V2h12v7"/><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="8" rx="1"/>' };
    toast.innerHTML = `<span class="toast-icon">${svg(icones[categorie] || icones.info)}</span><p></p><button type="button" class="toast-close" aria-label="Fermer">${svg('<path d="M18 6 6 18M6 6l12 12"/>')}</button>`;
    toast.querySelector("p").textContent = message;
    zone.append(toast);
    toast.querySelector(".toast-close").addEventListener("click", () => fermerToast(toast));
    setTimeout(() => fermerToast(toast), 5000);
  };

  /* ---------- Ondulation au clic ---------- */
  document.addEventListener("pointerdown", (e) => {
    const bouton = e.target.closest(".btn, button");
    if (!bouton || bouton.disabled || reduitMouvement) return;
    const rect = bouton.getBoundingClientRect();
    const taille = Math.max(rect.width, rect.height);
    const onde = document.createElement("span");
    onde.className = "ripple";
    onde.style.cssText = `width:${taille}px;height:${taille}px;left:${e.clientX - rect.left - taille / 2}px;top:${e.clientY - rect.top - taille / 2}px`;
    bouton.append(onde);
    onde.addEventListener("animationend", () => onde.remove());
  });

  /* ---------- Lumière qui suit la souris sur les tuiles ---------- */
  document.addEventListener("pointermove", (e) => {
    const tuile = e.target.closest(".product");
    if (!tuile) return;
    const r = tuile.getBoundingClientRect();
    tuile.style.setProperty("--mx", `${e.clientX - r.left}px`);
    tuile.style.setProperty("--my", `${e.clientY - r.top}px`);
  });

  /* ---------- Bouton en chargement à l'envoi ---------- */
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (e.defaultPrevented || !form.matches("[data-loading]")) return;
    const bouton = e.submitter || form.querySelector("[type=submit]");
    if (bouton) {
      bouton.classList.add("is-loading");
      setTimeout(() => { $$("[type=submit]", form).forEach((b) => { b.disabled = true; }); }, 0);
    }
  });

  /* ---------- Apparition au défilement ---------- */
  /* Seuil 0 : un bloc très haut (longue liste) apparaît dès qu'un bout entre
     à l'écran. Avec un seuil en %, il pouvait rester invisible et la page
     semblait vide. Filet de sécurité : tout s'affiche après 1,2 s. */
  const reveals = $$(".reveal");
  const toutAfficher = () => reveals.forEach((el) => el.classList.add("is-visible"));
  if ("IntersectionObserver" in window && !reduitMouvement) {
    const obs = new IntersectionObserver((entrees) => entrees.forEach((entree) => {
      if (entree.isIntersecting) { entree.target.classList.add("is-visible"); obs.unobserve(entree.target); }
    }), { threshold: 0, rootMargin: "0px 0px 80px 0px" });
    reveals.forEach((el) => obs.observe(el));
    setTimeout(toutAfficher, 1200);
  } else {
    toutAfficher();
  }

  /* ---------- Compteurs animés ---------- */
  const animerCompteur = (el) => {
    const cible = parseInt(el.dataset.countup, 10) || 0;
    const estMontant = /F$/.test(el.textContent.trim());
    if (reduitMouvement || cible === 0) return;
    const debut = performance.now();
    const duree = 1100;
    const pas = (t) => {
      const p = Math.min(1, (t - debut) / duree);
      const v = cible * (1 - Math.pow(1 - p, 4));
      el.textContent = estMontant ? formatF(v) : Math.round(v).toLocaleString("fr-FR");
      if (p < 1) requestAnimationFrame(pas);
    };
    requestAnimationFrame(pas);
  };
  $$("[data-countup]").forEach(animerCompteur);

  /* ---------- Modales ---------- */
  const ouvrirModale = (modale) => {
    modale.hidden = false;
    modale.classList.remove("is-closing");
    document.body.style.overflow = "hidden";
    setTimeout(() => modale.querySelector("input:not([type=hidden]):not([type=radio]):not([type=checkbox]), button:not([data-close])")?.focus(), 60);
  };
  const fermerModale = (modale) => {
    if (!modale || modale.hidden) return;
    modale.classList.add("is-closing");
    setTimeout(() => { modale.hidden = true; modale.classList.remove("is-closing"); document.body.style.overflow = ""; }, 240);
  };
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-close]")) fermerModale(e.target.closest(".modal"));
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") $$(".modal:not([hidden])").forEach(fermerModale);
  });
  window.VG.ouvrirModale = ouvrirModale;
  window.VG.fermerModale = fermerModale;

  /* ---------- Confirmation avant action sensible ---------- */
  const modaleConfirm = $("#confirm-modal");
  let formAConfirmer = null;
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (!form.matches("[data-confirm]") || form.dataset.confirmed) return;
    e.preventDefault();
    formAConfirmer = form;
    $("#confirm-text").textContent = form.dataset.confirm;
    ouvrirModale(modaleConfirm);
  }, true);
  $("#confirm-ok")?.addEventListener("click", () => {
    if (!formAConfirmer) return;
    formAConfirmer.dataset.confirmed = "1";
    fermerModale(modaleConfirm);
    const bouton = formAConfirmer.querySelector("button");
    bouton?.classList.add("is-loading");
    formAConfirmer.submit();
  });

  /* ---------- Onglets (avec ancre #) ---------- */
  const tabs = $("[data-tabs]");
  if (tabs) {
    const indicateur = $(".tab-indicator", tabs);
    const boutons = $$("[data-tab]", tabs);
    const placer = (bouton) => {
      if (!indicateur || !bouton) return;
      indicateur.style.width = `${bouton.offsetWidth}px`;
      indicateur.style.transform = `translateX(${bouton.offsetLeft}px)`;
    };
    const activer = (nom, maj = true) => {
      const bouton = boutons.find((b) => b.dataset.tab === nom) || boutons[0];
      boutons.forEach((b) => { b.classList.toggle("is-active", b === bouton); b.setAttribute("aria-selected", b === bouton); });
      $$("[data-tab-panel]").forEach((p) => p.classList.toggle("is-active", p.dataset.tabPanel === bouton.dataset.tab));
      placer(bouton);
      if (maj) history.replaceState(null, "", `#${bouton.dataset.tab}`);
      $$(`[data-tab-panel="${bouton.dataset.tab}"] .reveal`).forEach((el) => el.classList.add("is-visible"));
      document.dispatchEvent(new CustomEvent("vg:tab", { detail: bouton.dataset.tab }));
    };
    boutons.forEach((b) => b.addEventListener("click", () => activer(b.dataset.tab)));
    document.addEventListener("click", (e) => {
      const lien = e.target.closest("[data-tab-link]");
      if (lien) { e.preventDefault(); activer(lien.dataset.tabLink); window.scrollTo({ top: 0, behavior: "smooth" }); }
    });
    activer((location.hash || "").slice(1) || boutons[0].dataset.tab, false);
    window.addEventListener("resize", () => placer($(".tab.is-active", tabs)));
    window.addEventListener("load", () => placer($(".tab.is-active", tabs)));
    window.VG.activerOnglet = activer;
  }

  /* ---------- Filtre de recherche ---------- */
  $$("[data-filter]").forEach((champ) => {
    champ.addEventListener("input", () => {
      const q = champ.value.trim().toLowerCase();
      let visibles = 0;
      $$(champ.dataset.filter).forEach((el) => {
        const ok = !q || (el.dataset.name || el.textContent.toLowerCase()).includes(q);
        el.hidden = !ok;
        if (ok) visibles += 1;
        const groupe = el.closest("details");
        if (groupe && q && ok) groupe.open = true;
      });
      if (q) $$("details.cat-group").forEach((d) => { d.hidden = !d.querySelector(`${champ.dataset.filter}:not([hidden])`); });
      else $$("details.cat-group").forEach((d) => { d.hidden = false; });
      const vide = $("[data-filter-empty]");
      if (vide) vide.hidden = visibles > 0;
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || /input|textarea|select/i.test(document.activeElement.tagName)) return;
    const champ = $("[data-search-shortcut]");
    if (champ && champ.offsetParent) { e.preventDefault(); champ.focus(); }
  });

  /* ---------- Afficher le mot de passe ---------- */
  $$("[data-password-toggle]").forEach((b) => b.addEventListener("click", () => {
    const champ = b.parentElement.querySelector("input");
    champ.type = champ.type === "password" ? "text" : "password";
  }));
  const confirmation = $("[data-password-confirm]");
  if (confirmation) {
    const mdp = $("[data-password]");
    const verifier = () => confirmation.setCustomValidity(confirmation.value && confirmation.value !== mdp.value ? "Les mots de passe ne correspondent pas." : "");
    confirmation.addEventListener("input", verifier);
    mdp.addEventListener("input", verifier);
  }

  /* ---------- Écarts en direct (prise de poste / clôture) ---------- */
  const resumeEcarts = $("[data-gap-summary]");
  const champsAttendus = $$("[data-attendu]");
  const majEcart = (champ, anime = true) => {
    const conteneur = champ.closest(".count-row, .money-card");
    const badge = conteneur?.querySelector(".ecart");
    if (!badge) return;
    const attendu = parseInt(champ.dataset.attendu, 10) || 0;
    const estMontant = !!champ.closest(".champ-montant");
    if (champ.value === "") {
      badge.dataset.etat = "vide"; badge.textContent = "À compter";
    } else {
      const diff = (parseInt(champ.value, 10) || 0) - attendu;
      badge.dataset.etat = diff === 0 ? "ok" : diff > 0 ? "plus" : "moins";
      const valeur = estMontant ? formatF(Math.abs(diff)) : Math.abs(diff);
      badge.textContent = diff === 0 ? "✓ Conforme" : `${diff > 0 ? "+" : "−"}${valeur}`;
    }
    conteneur.classList.toggle("has-gap", badge.dataset.etat === "plus" || badge.dataset.etat === "moins");
    if (anime) { badge.classList.remove("bump"); void badge.offsetWidth; badge.classList.add("bump"); }
  };
  const majResume = () => {
    if (!resumeEcarts) return;
    const ecarts = champsAttendus.filter((c) => c.value !== "" && parseInt(c.value, 10) !== parseInt(c.dataset.attendu, 10)).length;
    const vides = champsAttendus.filter((c) => c.value === "").length;
    resumeEcarts.innerHTML = ecarts
      ? `<span class="pill pill-wait">${ecarts} écart${ecarts > 1 ? "s" : ""} détecté${ecarts > 1 ? "s" : ""}</span> Ils seront enregistrés.`
      : vides ? `<span class="pill pill-muted">${vides} montant${vides > 1 ? "s" : ""} à saisir</span>` : `<span class="pill pill-ok">Tout est conforme ✓</span>`;
  };
  champsAttendus.forEach((champ) => {
    majEcart(champ, false);
    champ.addEventListener("input", () => { majEcart(champ); majResume(); });
  });
  majResume();

  /* ---------- Réapprovisionnement : aperçu du nouveau stock ---------- */
  const selReappro = $("[data-reappro-select]");
  const qteReappro = $("[data-reappro-qty]");
  const apercu = $("[data-reappro-preview]");
  if (selReappro && qteReappro && apercu) {
    const maj = () => {
      const opt = selReappro.selectedOptions[0];
      if (!opt || !opt.value) { apercu.textContent = "Sélectionnez un produit pour voir le nouveau stock."; return; }
      const actuel = parseInt(opt.dataset.stock, 10) || 0;
      const ajout = parseInt(qteReappro.value, 10) || 0;
      apercu.innerHTML = `Stock actuel <b>${actuel}</b> → nouveau stock <b style="color:var(--green)">${actuel + ajout}</b>`;
    };
    selReappro.addEventListener("change", maj);
    qteReappro.addEventListener("input", maj);
    $$("[data-set-qty]").forEach((b) => b.addEventListener("click", () => { qteReappro.value = b.dataset.setQty; maj(); qteReappro.focus(); }));
    maj();
  }

  /* ---------- Motifs rapides (dépenses, pertes) ---------- */
  $$("[data-set-motif]").forEach((b) => b.addEventListener("click", () => {
    const champ = b.closest("form").querySelector("[data-motif]");
    if (champ) { champ.value = b.dataset.setMotif; champ.focus(); }
  }));

  /* ---------- Impression via un cadre caché (pas de pop-up bloquée) ---------- */
  const imprimer = (url) => {
    $$(".print-frame").forEach((f) => f.remove());
    const cadre = document.createElement("iframe");
    cadre.className = "print-frame";
    cadre.setAttribute("aria-hidden", "true");
    cadre.src = url;
    document.body.append(cadre);
    window.VG.toast("Préparation de l’impression…", "impression");
  };
  window.VG.imprimer = imprimer;
  document.addEventListener("click", (e) => {
    const bouton = e.target.closest("[data-print-url]");
    if (bouton) { e.preventDefault(); imprimer(bouton.dataset.printUrl); }
  });

  /* ---------- Ouverture générique d'une modale ---------- */
  document.addEventListener("click", (e) => {
    const bouton = e.target.closest("[data-open-modal]");
    const modale = bouton && $(bouton.dataset.openModal);
    if (modale) ouvrirModale(modale);
  });

  /* ---------- Listes qui s'appliquent dès qu'on change la valeur ---------- */
  document.addEventListener("change", (e) => {
    const champ = e.target.closest("[data-auto-submit]");
    if (!champ || !champ.form) return;
    if (champ.form.requestSubmit) champ.form.requestSubmit(); else champ.form.submit();
  });

  /* ---------- Modale à formulaire pré-rempli (renommer, corriger le stock…) ---------- */
  document.addEventListener("click", (e) => {
    const bouton = e.target.closest("[data-modal-form]");
    const modale = bouton && $(bouton.dataset.modalForm);
    if (!modale) return;
    const form = modale.querySelector("form");
    form.reset();
    if (bouton.dataset.action) form.action = bouton.dataset.action;
    const valeurs = JSON.parse(bouton.dataset.valeurs || "{}");
    Object.entries(valeurs).forEach(([cle, valeur]) => { if (form.elements[cle]) form.elements[cle].value = valeur; });
    $$("[data-modal-texte]", modale).forEach((el) => { el.textContent = valeurs[el.dataset.modalTexte] ?? ""; });
    ouvrirModale(modale);
  });

  /* ---------- Réinitialisation de mot de passe (admin) ---------- */
  const modaleReset = $("#reset-modal");
  $$("[data-reset-password]").forEach((b) => b.addEventListener("click", () => {
    const form = modaleReset.querySelector("form");
    form.action = b.dataset.action;
    form.reset();
    modaleReset.querySelector("[data-reset-nom]").textContent = b.dataset.nom;
    ouvrirModale(modaleReset);
  }));

  /* ---------- Confettis & succès ---------- */
  window.VG.celebrer = () => {
    if (reduitMouvement) return;
    const burst = document.createElement("div");
    burst.className = "success-burst";
    burst.innerHTML = `<svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="44"/><path d="M30 52 l14 14 l27 -30"/></svg>`;
    document.body.append(burst);
    setTimeout(() => burst.remove(), 1700);

    const canvas = document.createElement("canvas");
    canvas.className = "confetti";
    canvas.width = innerWidth; canvas.height = innerHeight;
    document.body.append(canvas);
    const ctx = canvas.getContext("2d");
    const couleurs = ["#ff7a1a", "#ffab4a", "#e8412f", "#ffffff", "#8a4520", "#36d399"];
    const pieces = Array.from({ length: 140 }, () => ({
      x: innerWidth / 2, y: innerHeight / 2,
      vx: (Math.random() - 0.5) * 18, vy: Math.random() * -16 - 4,
      r: Math.random() * 6 + 3, c: couleurs[Math.floor(Math.random() * couleurs.length)],
      a: Math.random() * Math.PI, va: (Math.random() - 0.5) * 0.3,
    }));
    const debut = performance.now();
    const frame = (t) => {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      pieces.forEach((p) => {
        p.vy += 0.45; p.vx *= 0.99; p.x += p.vx; p.y += p.vy; p.a += p.va;
        ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.a);
        ctx.fillStyle = p.c; ctx.fillRect(-p.r, -p.r / 2, p.r * 2, p.r);
        ctx.restore();
      });
      if (t - debut < 2600) requestAnimationFrame(frame); else canvas.remove();
    };
    requestAnimationFrame(frame);
  };
})();
