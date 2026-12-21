/* VIGNERON — écran de caisse : panier, tickets, encaissement */
(() => {
  "use strict";
  const { $, $$, formatF, reduitMouvement } = window.VG;
  const donnees = JSON.parse($("#caisse-data")?.textContent || "{}");

  /* ======================================================================
     Panier
     ====================================================================== */
  const form = $("[data-cart]");
  const zoneLignes = $("[data-cart-lines]");
  const vide = $("[data-cart-empty]");
  const panier = new Map(); // id -> { nom, prix, dispo, qte }
  const tuiles = new Map($$("[data-product]").map((t) => [t.dataset.id, t]));
  const CLE = "vg-panier";

  const rebond = (el) => { if (!el) return; el.classList.remove("bump"); void el.offsetWidth; el.classList.add("bump"); };

  const rendre = (idAnime) => {
    let total = 0;
    let articles = 0;
    zoneLignes.innerHTML = "";
    panier.forEach((l, id) => {
      total += l.prix * l.qte;
      articles += l.qte;
      const ligne = document.createElement("div");
      ligne.className = "cart-line";
      if (id !== idAnime) ligne.style.animation = "none";
      ligne.dataset.id = id;
      ligne.innerHTML = `
        <div><div class="cart-line-name"></div><div class="cart-line-unit">${formatF(l.prix)} × ${l.qte} · ${l.dispo - l.qte} restant${l.dispo - l.qte > 1 ? "s" : ""}</div></div>
        <div class="cart-line-total">${formatF(l.prix * l.qte)}</div>
        <div class="stepper">
          <button type="button" data-moins aria-label="Retirer un">−</button>
          <output>${l.qte}</output>
          <button type="button" data-plus aria-label="Ajouter un" ${l.qte >= l.dispo ? "disabled" : ""}>+</button>
        </div>
        <button type="button" class="btn btn-xs btn-soft-danger" data-retirer style="justify-self:end">Retirer</button>
        <input type="hidden" name="produit_id" value="${id}">
        <input type="hidden" name="quantite" value="${l.qte}">`;
      ligne.querySelector(".cart-line-name").textContent = l.nom;
      zoneLignes.append(ligne);
    });
    vide.hidden = panier.size > 0;
    $$("[data-cart-total]").forEach((el) => { el.textContent = formatF(total); });
    $$("[data-cart-count]").forEach((el) => { el.textContent = articles; });
    $$("[data-cart-submit]").forEach((b) => { b.disabled = panier.size === 0; });
    $$("[data-cart-open]").forEach((b) => b.classList.toggle("is-empty", panier.size === 0));
    tuiles.forEach((tuile, id) => {
      const l = panier.get(id);
      tuile.classList.toggle("in-cart", !!l);
      tuile.querySelector("[data-qty]").textContent = l ? l.qte : 0;
    });
    try { sessionStorage.setItem(CLE, JSON.stringify([...panier])); } catch (e) { /* ignore */ }
  };

  const animerTotal = () => {
    $$("[data-cart-total]").forEach(rebond);
    $$("[data-cart-count]").forEach(rebond);
  };

  const voler = (depuis) => {
    if (reduitMouvement) return;
    const cible = window.innerWidth <= 980 ? $("[data-cart-open]") : $(".cart-head [data-cart-count]");
    if (!cible || !depuis) return;
    const a = depuis.getBoundingClientRect();
    const b = cible.getBoundingClientRect();
    const piece = document.createElement("div");
    piece.className = "flyer";
    piece.textContent = "+1";
    piece.style.left = `${a.left + a.width / 2 - 15}px`;
    piece.style.top = `${a.top + a.height / 2 - 15}px`;
    document.body.append(piece);
    const dx = b.left + b.width / 2 - (a.left + a.width / 2);
    const dy = b.top + b.height / 2 - (a.top + a.height / 2);
    piece.animate([
      { transform: "translate(0,0) scale(1)", opacity: 1 },
      { transform: `translate(${dx * 0.5}px, ${dy * 0.5 - 80}px) scale(1.2)`, opacity: 1, offset: 0.5 },
      { transform: `translate(${dx}px, ${dy}px) scale(.4)`, opacity: 0.2 },
    ], { duration: 650, easing: "cubic-bezier(.5,0,.3,1)" }).onfinish = () => { piece.remove(); animerTotal(); };
  };

  const ajouter = (tuile) => {
    const id = tuile.dataset.id;
    const dispo = parseInt(tuile.dataset.dispo, 10) || 0;
    const ligne = panier.get(id) || { nom: tuile.dataset.nom, prix: parseInt(tuile.dataset.prix, 10) || 0, dispo, qte: 0 };
    if (ligne.qte >= dispo) {
      window.VG.toast(`Stock disponible atteint pour ${ligne.nom} (${dispo}).`, "erreur");
      tuile.animate([{ transform: "translateX(0)" }, { transform: "translateX(-6px)" }, { transform: "translateX(6px)" }, { transform: "translateX(0)" }], { duration: 300 });
      return;
    }
    const nouveau = !panier.has(id);
    ligne.qte += 1;
    panier.set(id, ligne);
    tuile.classList.remove("pop"); void tuile.offsetWidth; tuile.classList.add("pop");
    rendre(nouveau ? id : null);
    voler(tuile);
    if (reduitMouvement) animerTotal();
  };

  const modifier = (id, delta) => {
    const ligne = panier.get(id);
    if (!ligne) return;
    ligne.qte = Math.min(ligne.dispo, ligne.qte + delta);
    if (ligne.qte <= 0) { retirer(id); return; }
    rendre();
    animerTotal();
  };

  const retirer = (id) => {
    const el = zoneLignes.querySelector(`[data-id="${id}"]`);
    const fin = () => { panier.delete(id); rendre(); animerTotal(); };
    if (el && !reduitMouvement) { el.style.animation = ""; el.classList.add("is-leaving"); setTimeout(fin, 230); } else fin();
  };

  if (form) {
    tuiles.forEach((tuile) => tuile.addEventListener("click", () => ajouter(tuile)));
    zoneLignes.addEventListener("click", (e) => {
      const ligne = e.target.closest(".cart-line");
      if (!ligne) return;
      if (e.target.closest("[data-plus]")) modifier(ligne.dataset.id, 1);
      else if (e.target.closest("[data-moins]")) modifier(ligne.dataset.id, -1);
      else if (e.target.closest("[data-retirer]")) retirer(ligne.dataset.id);
    });
    $("[data-cart-clear]")?.addEventListener("click", () => { panier.clear(); rendre(); animerTotal(); });
    const ouvrir = () => form.classList.add("is-open");
    const fermer = () => form.classList.remove("is-open");
    $("[data-cart-open]")?.addEventListener("click", ouvrir);
    $("[data-cart-close]")?.addEventListener("click", fermer);
    form.addEventListener("submit", () => { try { sessionStorage.removeItem(CLE); } catch (e) { /* ignore */ } });

    // Restaure un panier non envoyé (ex. erreur de validation, rechargement)
    try {
      const sauve = JSON.parse(sessionStorage.getItem(CLE) || "[]");
      sauve.forEach(([id, l]) => {
        const tuile = tuiles.get(id);
        if (!tuile) return;
        const dispo = parseInt(tuile.dataset.dispo, 10) || 0;
        if (dispo > 0) panier.set(id, { ...l, prix: parseInt(tuile.dataset.prix, 10) || l.prix, dispo, qte: Math.min(l.qte, dispo) });
      });
    } catch (e) { /* ignore */ }
    rendre();

    // Raccourci clavier : Entrée dans la recherche => ajoute le 1er produit visible
    $("[data-search-shortcut]")?.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      const premier = [...tuiles.values()].find((t) => !t.hidden && !t.disabled);
      if (premier) ajouter(premier);
    });
  }

  /* ======================================================================
     Catégories + destination du panier (nouveau ticket / ticket ouvert)
     ====================================================================== */
  $$("[data-categorie]").forEach((chip) => chip.addEventListener("click", () => {
    const cat = chip.dataset.categorie;
    $$("[data-categorie]").forEach((c) => c.classList.toggle("is-active", c === chip));
    let n = 0;
    tuiles.forEach((t) => {
      const off = cat !== "*" && t.dataset.cat !== cat;
      t.classList.toggle("cat-off", off);
      if (!off) { t.style.animation = reduitMouvement ? "none" : `monter .4s ${Math.min(n, 12) * 30}ms both var(--ease)`; n += 1; }
    });
  }));

  const cible = $("[data-cart-target]");
  const blocServeuse = $("[data-cart-serveuse]");
  const libelleSubmit = $("[data-cart-submit-label]");
  const majCible = () => {
    if (!cible) return;
    const ajout = !!cible.value;
    if (blocServeuse) {
      blocServeuse.hidden = ajout;
      const sel = blocServeuse.querySelector("select");
      if (sel) sel.required = !ajout;
    }
    if (libelleSubmit) libelleSubmit.textContent = ajout ? `Ajouter au ticket ${(cible.selectedOptions[0].textContent.match(/n° [\w-]+/) || ["n° ?"])[0]}` : "Enregistrer le ticket";
    form?.classList.toggle("halo", ajout);
    const titre = $("[data-cart-title]");
    if (titre) titre.textContent = ajout ? "Ajout au ticket" : "Nouveau ticket";
  };
  cible?.addEventListener("change", majCible);
  majCible();
  document.addEventListener("click", (e) => {
    const bouton = e.target.closest("[data-add-to]");
    if (!bouton || !cible) return;
    cible.value = bouton.dataset.addTo;
    majCible();
    window.VG.activerOnglet?.("vente");
    window.scrollTo({ top: 0, behavior: "smooth" });
    if (window.innerWidth <= 980) form.classList.add("is-open");
    window.VG.toast("Touchez les produits à ajouter à ce ticket.", "info");
  });

  /* ======================================================================
     Filtre des tickets
     ====================================================================== */
  const tickets = $$("[data-ticket-grid] .ticket");
  const videTickets = $("[data-chip-empty]");
  const filtrer = (statut) => {
    let n = 0;
    // Relu à chaque fois : le mode hors ligne ajoute ses propres tickets.
    $$("[data-ticket-grid] .ticket").forEach((t, i) => {
      const ok = statut === "*" || t.dataset.statut === statut;
      t.hidden = !ok;
      if (ok) { t.style.animation = reduitMouvement ? "none" : `monter .45s ${Math.min(n, 10) * 45}ms both var(--ease)`; n += 1; }
    });
    if (videTickets) videTickets.hidden = n > 0;
    $$("[data-chip]").forEach((c) => c.classList.toggle("is-active", c.dataset.chip === statut));
  };
  $$("[data-chip]").forEach((c) => c.addEventListener("click", () => filtrer(c.dataset.chip)));
  if (tickets.length) filtrer("EN_ATTENTE");

  // Met en valeur le ticket qui vient d'être créé ou encaissé
  if (location.hash === "#tickets" && $(".toast-succes") && tickets[0]) {
    if (tickets[0].dataset.statut === "PAYEE") filtrer("PAYEE");
    tickets[0].classList.add("is-new");
    setTimeout(() => tickets[0].classList.remove("is-new"), 2600);
  }

  /* ======================================================================
     Modale d'encaissement
     ====================================================================== */
  const modale = $("#pay-modal");
  const payForm = $("[data-pay-form]");
  if (modale && payForm) {
    const champCash = $("[data-pay-cash]", payForm);
    const champOm = $("[data-pay-om]", payForm);
    const resultat = $("[data-pay-result]", payForm);
    const libelle = $("[data-pay-label]", payForm);
    const diffEl = $("[data-pay-diff]", payForm);
    const choix = $("[data-change]", payForm);
    const radioRendue = $("[data-change-rendue]", payForm);
    const radioAvoir = $("[data-change-avoir]", payForm);
    const valider = $("[data-pay-submit]", payForm);
    const prefImpression = $("[data-print-pref]", payForm);
    const plafond = donnees.plafondAvoir || 500;
    let total = 0;

    try { prefImpression.checked = localStorage.getItem("vg-imprimer-recu") === "1"; } catch (e) { /* ignore */ }
    prefImpression.addEventListener("change", () => { try { localStorage.setItem("vg-imprimer-recu", prefImpression.checked ? "1" : "0"); } catch (e) { /* ignore */ } });

    const calculer = () => {
      const cash = Math.max(0, parseInt(champCash.value, 10) || 0);
      const om = Math.max(0, parseInt(champOm.value, 10) || 0);
      const diff = cash + om - total;
      if (diff < 0) {
        resultat.dataset.etat = "manque"; libelle.textContent = "Il manque"; diffEl.textContent = formatF(-diff);
        choix.hidden = true; valider.disabled = true;
        return;
      }
      if (diff === 0) {
        resultat.dataset.etat = "exact"; libelle.textContent = "Compte juste ✓"; diffEl.textContent = formatF(0);
        choix.hidden = true; valider.disabled = false;
        radioRendue.checked = true;
        return;
      }
      resultat.dataset.etat = "monnaie"; libelle.textContent = "À rendre au client"; diffEl.textContent = formatF(diff);
      choix.hidden = false;
      radioRendue.disabled = cash < diff;
      radioAvoir.disabled = diff > plafond;
      if (radioRendue.disabled && !radioAvoir.disabled) radioAvoir.checked = true;
      if (radioAvoir.disabled && !radioRendue.disabled) radioRendue.checked = true;
      valider.disabled = (radioRendue.checked && radioRendue.disabled) || (radioAvoir.checked && radioAvoir.disabled) || (radioRendue.disabled && radioAvoir.disabled);
    };

    /* Modes : Espèces, Mobile Money ou les deux. Seuls les champs utiles restent visibles. */
    const zones = $$("[data-pay-zone]", payForm);
    const zoneSugg = $("[data-pay-sugg]", payForm);
    const boutonsMode = $$("[data-pay-mode]", payForm);
    let mode = "cash";
    const suggestions = () => {
      const out = [];
      [500, 1000, 2000, 5000, 10000].forEach((pas) => {
        const v = Math.ceil(total / pas) * pas;
        if (v > total && !out.includes(v)) out.push(v);
      });
      return out.slice(0, 3);
    };
    const dessinerSugg = () => {
      if (!zoneSugg) return;
      const cash = parseInt(champCash.value, 10) || 0;
      const montants = mode === "cash" ? [total, ...suggestions()] : [];
      zoneSugg.innerHTML = montants.map((v, i) => `<button type="button" data-sugg="${v}" class="${cash === v ? "is-on" : ""}"><b>${formatF(v)}</b><small>${i === 0 ? "Compte juste" : `Rendre ${formatF(v - total)}`}</small></button>`).join("");
    };
    const choisirMode = (m) => {
      mode = m;
      boutonsMode.forEach((b) => { const on = b.dataset.payMode === m; b.classList.toggle("is-on", on); b.setAttribute("aria-selected", on); });
      zones.forEach((z) => { z.hidden = !(m === "mix" || z.dataset.payZone === m); });
      if (m === "cash") { champCash.value = total; champOm.value = 0; }
      else if (m === "om") { champCash.value = 0; champOm.value = total; }
      else { const c = Math.floor(total / 2 / 500) * 500; champCash.value = c; champOm.value = total - c; }
      dessinerSugg();
      calculer();
    };
    boutonsMode.forEach((b) => b.addEventListener("click", () => choisirMode(b.dataset.payMode)));
    zoneSugg?.addEventListener("click", (e) => {
      const b = e.target.closest("[data-sugg]");
      if (!b) return;
      champCash.value = b.dataset.sugg;
      dessinerSugg();
      calculer();
    });

    [champCash, champOm].forEach((c) => c.addEventListener("input", () => { dessinerSugg(); calculer(); }));
    [radioRendue, radioAvoir].forEach((r) => r.addEventListener("change", calculer));
    $$("[data-quick]", payForm).forEach((b) => b.addEventListener("click", () => {
      const q = b.dataset.quick;
      if (q === "exact") { champCash.value = total; champOm.value = 0; }
      else if (q === "om") { champOm.value = total; champCash.value = 0; }
      else if (q === "reset") { champCash.value = 0; champOm.value = 0; }
      else { champCash.value = (parseInt(champCash.value, 10) || 0) + parseInt(q, 10); }
      champCash.animate([{ transform: "scale(1.04)" }, { transform: "scale(1)" }], { duration: 220 });
      calculer();
    }));

    document.addEventListener("click", (e) => {
      const bouton = e.target.closest("[data-pay]");
      if (!bouton) return;
      total = parseInt(bouton.dataset.total, 10) || 0;
      payForm.action = bouton.dataset.action;
      $("[data-pay-numero]", payForm).textContent = bouton.dataset.numero;
      $("[data-pay-total]", payForm).textContent = formatF(total);
      radioRendue.checked = true;
      valider.classList.remove("is-loading");
      choisirMode("cash");
      window.VG.ouvrirModale(modale);
    });

    // Un radio « off » ne doit pas envoyer monnaie_remise=on
    payForm.addEventListener("submit", () => {
      if (radioAvoir.checked) radioRendue.checked = false;
    });
  }

  /* ======================================================================
     Après redirection : célébration et impression automatique
     ====================================================================== */
  // Page servie depuis le cache hors connexion : on ne rejoue ni fête ni impression.
  if (document.documentElement.dataset.cache) return;
  if (donnees.celebrer) setTimeout(() => window.VG.celebrer(), 250);
  if (donnees.imprimer) setTimeout(() => window.VG.imprimer(donnees.imprimer), donnees.celebrer ? 900 : 300);
})();
