/* VIGNERON — mode hors ligne de la caisse.
 *
 * Sans réseau, les ventes, ajouts, encaissements, dépenses et la clôture sont
 * gardés dans le navigateur (IndexedDB), dans l'ordre où ils ont été faits.
 * Au retour du réseau, ils partent vers /caisse/api/synchroniser. Chaque
 * opération porte un identifiant unique : le serveur ne l'applique qu'une fois,
 * même si elle arrive deux fois.
 */
(() => {
  "use strict";
  const { $, $$, formatF } = window.VG || {};
  if (!$) return;

  const NOM_BASE = "vg-hors-ligne";
  const VERSION_BASE = 2;
  const config = JSON.parse($("#hors-ligne-config")?.textContent || "{}");
  const donneesCaisse = JSON.parse($("#caisse-data")?.textContent || "{}");
  const surCaisse = !!donneesCaisse.sessionId;

  /* ---------------------------------------------------------- Base locale */
  const ouvrirBase = () => new Promise((ok, ko) => {
    const req = indexedDB.open(NOM_BASE, VERSION_BASE);
    req.onupgradeneeded = () => {
      const base = req.result;
      if (!base.objectStoreNames.contains("file")) base.createObjectStore("file", { keyPath: "id", autoIncrement: true });
      if (!base.objectStoreNames.contains("meta")) base.createObjectStore("meta");
      if (!base.objectStoreNames.contains("operations")) base.createObjectStore("operations", { keyPath: "id" });
    };
    req.onsuccess = () => ok(req.result);
    req.onerror = () => ko(req.error);
  });
  const tx = async (store, mode, action) => {
    const base = await ouvrirBase();
    return new Promise((ok, ko) => {
      const t = base.transaction(store, mode);
      const r = action(t.objectStore(store));
      t.oncomplete = () => ok(r && "result" in r ? r.result : undefined);
      t.onerror = () => ko(t.error);
    });
  };
  const lireMeta = (cle) => tx("meta", "readonly", (s) => s.get(cle)).catch(() => undefined);
  const ecrireMeta = (cle, valeur) => tx("meta", "readwrite", (s) => s.put(valeur, cle));
  const toutesOperations = async () => {
    const ops = (await tx("operations", "readonly", (s) => s.getAll()).catch(() => [])) || [];
    return ops.sort((a, b) => a.ordre - b.ordre);
  };
  const enregistrerOperation = (op) => tx("operations", "readwrite", (s) => s.put(op));
  const supprimerOperation = (id) => tx("operations", "readwrite", (s) => s.delete(id));

  const nouvelId = () => (crypto.randomUUID ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`);

  /* ------------------------------------------------------ État du réseau */
  let pingOk = navigator.onLine;
  const enLigne = () => navigator.onLine && pingOk;
  const ping = async () => {
    if (!config.ping) return enLigne();
    if (!navigator.onLine) { pingOk = false; return false; }
    try {
      const ctrl = new AbortController();
      const minuteur = setTimeout(() => ctrl.abort(), 4000);
      const rep = await fetch(`${config.ping}?t=${Date.now()}`, { cache: "no-store", signal: ctrl.signal });
      clearTimeout(minuteur);
      pingOk = rep.ok;
    } catch (e) { pingOk = false; }
    return pingOk;
  };

  /* -------------------------------------------- Session et numérotation */
  const sessionCourante = async () => {
    if (surCaisse) {
      const s = { sessionId: donneesCaisse.sessionId, typeSession: donneesCaisse.typeSession,
        personnelId: donneesCaisse.personnelId };
      const ancienne = await lireMeta("session");
      if (!ancienne || ancienne.sessionId !== s.sessionId) await ecrireMeta("session", { ...s, cloturee: false });
      else s.cloturee = !!ancienne.cloturee;
      return s;
    }
    return (await lireMeta("session")) || null;
  };
  const numeroProvisoire = async () => {
    const n = ((await lireMeta("compteur")) || 0) + 1;
    await ecrireMeta("compteur", n);
    return `H-${n}`;
  };

  /* ------------------------------ Formulaire -> opération à synchroniser */
  const entrees = (form, submitter) => {
    const fd = new FormData(form, submitter || undefined);
    return [...fd.entries()].filter(([, v]) => typeof v === "string");
  };
  const valeur = (liste, cle) => (liste.find(([k]) => k === cle) || [])[1];
  const valeurs = (liste, cle) => liste.filter(([k]) => k === cle).map(([, v]) => v);

  const prixProduit = (id) => {
    const tuile = $(`[data-product][data-id="${id}"]`);
    return tuile ? { nom: tuile.dataset.nom, prix: parseInt(tuile.dataset.prix, 10) || 0 } : { nom: `Produit ${id}`, prix: 0 };
  };

  /* Transforme un envoi de formulaire en opération. Sert aux formulaires
     interceptés ici et à ceux que le service worker a mis de côté. */
  const operationDepuis = async (chemin, liste, session, quand) => {
    const base = { id: nouvelId(), cree_le: new Date(quand || Date.now()).toISOString(), ordre: Date.now() + Math.random(),
      personnel_id: session.personnelId, session_id: session.sessionId };
    if (/\/caisse\/tickets\/?$/.test(chemin)) {
      const ids = valeurs(liste, "produit_id");
      const qtes = valeurs(liste, "quantite");
      const lignes = ids.map((id, i) => ({ produit_id: parseInt(id, 10), quantite: parseInt(qtes[i], 10) || 0 }))
        .filter((l) => l.produit_id && l.quantite > 0);
      if (!lignes.length) return null;
      const affichage = lignes.map((l) => ({ ...prixProduit(l.produit_id), qte: l.quantite }));
      const total = affichage.reduce((s, l) => s + l.prix * l.qte, 0);
      const cible = valeur(liste, "commande_id") || "";
      if (cible.startsWith("local:")) return { ...base, type: "ajout", ref: cible.slice(6), lignes, affichage, total };
      if (cible) return { ...base, type: "ajout", commande_id: parseInt(cible, 10), lignes, affichage, total };
      return { ...base, type: "ticket", lignes, affichage, total, numero: await numeroProvisoire(),
        libelle: valeur(liste, "libelle") || "", serveuse_id: valeur(liste, "serveuse_id") || null };
    }
    const payer = chemin.match(/\/caisse\/tickets\/(\d+)\/payer\/?$/);
    if (payer) {
      return { ...base, type: "paiement", commande_id: parseInt(payer[1], 10), cash: valeur(liste, "cash") || "0",
        mobile_money: valeur(liste, "mobile_money") || "0", monnaie_remise: valeur(liste, "monnaie_remise") !== "off" };
    }
    if (/\/caisse\/depenses\/?$/.test(chemin)) {
      return { ...base, type: "depense", motif: valeur(liste, "motif") || "", montant: valeur(liste, "montant") || "0" };
    }
    if (/\/caisse\/cloture\/?$/.test(chemin)) {
      return { ...base, type: "cloture", montant_final_cash: valeur(liste, "montant_final_cash") || "",
        montant_final_om: valeur(liste, "montant_final_om") || "" };
    }
    return null;
  };

  /* Envois que le service worker a gardés quand le réseau a coupé en plein envoi. */
  const recupererFileServiceWorker = async (session) => {
    if (!session) return { convertis: 0, ignores: 0 };
    const bruts = (await tx("file", "readonly", (s) => s.getAll()).catch(() => [])) || [];
    let convertis = 0;
    let ignores = 0;
    for (const brut of bruts) {
      const chemin = new URL(brut.url, location.origin).pathname;
      const op = await operationDepuis(chemin, brut.corps || [], session, brut.date);
      if (op) { op.ordre = brut.date || op.ordre; await enregistrerOperation(op); convertis += 1; } else ignores += 1;
      await tx("file", "readwrite", (s) => s.delete(brut.id));
    }
    return { convertis, ignores };
  };

  /* ----------------------------------------------------------- Affichage */
  let bandeau = null;
  const creerBandeau = () => {
    if (bandeau) return bandeau;
    bandeau = document.createElement("div");
    bandeau.className = "offline-banner";
    bandeau.setAttribute("role", "status");
    bandeau.hidden = true;
    bandeau.innerHTML = '<span class="offline-dot" aria-hidden="true"></span><span data-texte></span>'
      + '<button type="button" class="btn btn-xs btn-ghost" data-sync-now hidden>Envoyer maintenant</button>';
    const zone = $("main") || document.body;
    zone.prepend(bandeau);
    bandeau.querySelector("[data-sync-now]").addEventListener("click", () => synchroniser({ manuel: true }));
    return bandeau;
  };
  const majBandeau = async (message) => {
    const b = creerBandeau();
    const session = await sessionCourante();
    const ops = (await toutesOperations()).filter((o) => !session || o.personnel_id === session.personnelId);
    const autres = (await toutesOperations()).length - ops.length;
    const texte = b.querySelector("[data-texte]");
    const bouton = b.querySelector("[data-sync-now]");
    b.dataset.etat = enLigne() ? "en-ligne" : "hors-ligne";
    if (message) texte.textContent = message;
    else if (!enLigne()) texte.textContent = ops.length
      ? `Hors ligne · ${ops.length} opération${ops.length > 1 ? "s" : ""} gardée${ops.length > 1 ? "s" : ""} sur cet appareil`
      : "Hors ligne · les ventes seront gardées sur cet appareil";
    else if (ops.length) texte.textContent = `${ops.length} opération${ops.length > 1 ? "s" : ""} en attente d’envoi`;
    else if (autres) texte.textContent = `${autres} opération${autres > 1 ? "s" : ""} d’un autre caissier attend${autres > 1 ? "ent" : ""} sa connexion`;
    else texte.textContent = "";
    bouton.hidden = !(enLigne() && ops.length);
    b.hidden = !texte.textContent;
  };

  const majStockTuiles = (ops) => {
    const reserve = {};
    ops.filter((o) => o.type === "ticket" || o.type === "ajout").forEach((o) => o.lignes.forEach((l) => {
      reserve[l.produit_id] = (reserve[l.produit_id] || 0) + l.quantite;
    }));
    $$("[data-product]").forEach((tuile) => {
      if (!tuile.dataset.dispoServeur) tuile.dataset.dispoServeur = tuile.dataset.dispo;
      const dispo = Math.max(0, (parseInt(tuile.dataset.dispoServeur, 10) || 0) - (reserve[tuile.dataset.id] || 0));
      tuile.dataset.dispo = dispo;
      tuile.disabled = dispo <= 0;
      tuile.classList.toggle("is-out", dispo <= 0);
      const etiquette = tuile.querySelector(".product-stock");
      if (etiquette) etiquette.textContent = dispo <= 0 ? "Épuisé" : `${dispo} dispo`;
    });
  };

  const echapper = (texte) => String(texte ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[c]));

  const majTickets = (ops) => {
    const grille = $("[data-ticket-grid]");
    if (!grille) return;
    $$(".ticket[data-local]", grille).forEach((t) => t.remove());
    const payes = new Set(ops.filter((o) => o.type === "paiement").map((o) => o.ref || `srv:${o.commande_id}`));
    const ajouts = {};
    ops.filter((o) => o.type === "ajout").forEach((o) => {
      const cle = o.ref || `srv:${o.commande_id}`;
      (ajouts[cle] = ajouts[cle] || []).push(o);
    });

    // Tickets du serveur encaissés ou complétés hors ligne
    $$(".ticket", grille).forEach((carte) => {
      const bouton = carte.querySelector("[data-pay]");
      const id = (bouton?.dataset.action || "").match(/tickets\/(\d+)\/payer/)?.[1] || carte.dataset.commandeId;
      if (!id) return;
      carte.dataset.commandeId = id;
      const cle = `srv:${id}`;
      if (payes.has(cle)) {
        carte.dataset.statut = "PAYEE";
        carte.classList.add("is-payee", "is-offline");
        carte.querySelectorAll(".ticket-actions > *").forEach((el) => { el.hidden = true; });
        if (!carte.querySelector("[data-offline-pill]")) carte.querySelector(".ticket-head")?.insertAdjacentHTML("beforeend", '<span class="pill pill-wait" data-offline-pill>Encaissé hors ligne</span>');
      }
      if (ajouts[cle] && bouton) {
        const total = (parseInt(bouton.dataset.totalServeur || bouton.dataset.total, 10) || 0)
          + ajouts[cle].reduce((s, o) => s + o.total, 0);
        bouton.dataset.totalServeur = bouton.dataset.totalServeur || bouton.dataset.total;
        bouton.dataset.total = total;
        const totalEl = carte.querySelector(".ticket-total");
        if (totalEl) totalEl.textContent = `${formatF(total)} · ajout hors ligne`;
      }
    });

    // Tickets créés hors ligne
    const locaux = ops.filter((o) => o.type === "ticket");
    locaux.slice().reverse().forEach((o) => {
      const lignes = [...o.affichage, ...(ajouts[o.id] || []).flatMap((a) => a.affichage)];
      const total = o.total + (ajouts[o.id] || []).reduce((s, a) => s + a.total, 0);
      const paye = payes.has(o.id);
      const carte = document.createElement("article");
      carte.className = `ticket is-${paye ? "payee" : "en_attente"} is-offline`;
      carte.dataset.statut = paye ? "PAYEE" : "EN_ATTENTE";
      carte.dataset.local = o.id;
      carte.innerHTML = `
        <div class="ticket-head">
          <span class="ticket-num"><small>N°</small> ${echapper(o.numero)}${o.libelle ? ` <span class="pill pill-muted" style="vertical-align:3px">${echapper(o.libelle)}</span>` : ""}</span>
          <span class="pill pill-wait">${paye ? "Encaissé hors ligne" : "Hors ligne"}</span>
        </div>
        <div class="ticket-meta"><span>Numéro définitif attribué à l’envoi</span></div>
        <ul class="ticket-lines">${lignes.map((l) => `<li><span>${l.qte} × ${echapper(l.nom)}</span><b>${formatF(l.prix * l.qte)}</b></li>`).join("")}</ul>
        <div class="ticket-foot">
          <span class="ticket-total">${formatF(total)}</span>
          <div class="ticket-actions">${paye ? "" : `
            <button type="button" class="btn btn-icon btn-sm btn-ghost" title="Ajouter des articles" aria-label="Ajouter des articles" data-add-to="local:${o.id}">+</button>
            <button type="button" class="btn btn-sm btn-success" data-pay data-ref="${o.id}" data-action="" data-total="${total}" data-numero="${echapper(o.numero)}">Encaisser</button>`}
          </div>
        </div>`;
      grille.prepend(carte);
    });

    // Destinations possibles du panier
    const cible = $("[data-cart-target]");
    if (cible) {
      $$("option[data-local]", cible).forEach((opt) => opt.remove());
      locaux.filter((o) => !payes.has(o.id)).forEach((o) => {
        const opt = document.createElement("option");
        opt.value = `local:${o.id}`;
        opt.dataset.local = "1";
        opt.textContent = `Ajouter au n° ${o.numero} (hors ligne)`;
        cible.append(opt);
      });
    }

    // Compteur de l'onglet Tickets
    const attente = $$(".ticket", grille).filter((t) => t.dataset.statut === "EN_ATTENTE").length;
    const compteur = $('[data-tab="tickets"] .count');
    if (compteur) { compteur.textContent = attente; compteur.classList.toggle("is-hot", attente > 0); }
    const chip = $('[data-chip="EN_ATTENTE"] b');
    if (chip) chip.textContent = attente;
    $('[data-chip].is-active')?.click();
  };

  const rafraichir = async (message) => {
    const session = await sessionCourante();
    const ops = (await toutesOperations()).filter((o) => !session || o.personnel_id === session.personnelId);
    if (surCaisse) {
      const dePage = ops.filter((o) => o.session_id === donneesCaisse.sessionId);
      majStockTuiles(dePage);
      majTickets(dePage);
    }
    await majBandeau(message);
  };

  /* ------------------------------------- Interception des formulaires */
  const typeFormulaire = (form) => form.dataset.horsLigne || null;

  document.addEventListener("submit", async (e) => {
    const form = e.target;
    const type = typeFormulaire(form);
    if (!type) return;
    const refLocale = type === "paiement" ? form.dataset.ref : null;
    const versLocal = type === "ticket" && (form.querySelector("[data-cart-target]")?.value || "").startsWith("local:");
    if (enLigne() && !refLocale && !versLocal) {
      if (!navigator.onLine) return;
      // Le réseau peut mentir : on vérifie d'abord, en gardant le formulaire en main.
      e.preventDefault();
      const ok = await ping();
      if (ok) { HTMLFormElement.prototype.submit.call(form); return; }
    } else {
      e.preventDefault();
    }
    e.stopImmediatePropagation();
    await garderHorsLigne(form, e.submitter, type);
  }, true);

  const garderHorsLigne = async (form, submitter, type) => {
    const session = await sessionCourante();
    if (!session) {
      window.VG.toast("Pas de réseau et aucune session connue sur cet appareil : ouvrez d’abord la caisse en ligne.", "erreur");
      return;
    }
    if (session.cloturee && type !== "cloture") {
      window.VG.toast("La clôture de cette session attend d’être envoyée : aucune nouvelle opération possible.", "erreur");
      return;
    }
    const liste = entrees(form, submitter);
    let op;
    if (type === "paiement" && form.dataset.ref) {
      op = await operationDepuis("/caisse/tickets/0/payer", liste, session);
      delete op.commande_id;
      op.ref = form.dataset.ref;
    } else {
      op = await operationDepuis(new URL(form.action, location.origin).pathname, liste, session);
    }
    if (!op) { window.VG.toast("Rien à enregistrer.", "erreur"); return; }
    if (op.type === "depense" && !(op.motif.trim() && parseInt(op.montant, 10) > 0)) {
      window.VG.toast("Indiquez un motif et un montant positif.", "erreur");
      return;
    }
    await enregistrerOperation(op);

    let message = "Gardé sur cet appareil : envoi au retour du réseau.";
    if (op.type === "ticket") {
      message = `Ticket ${op.numero} gardé hors ligne (${formatF(op.total)}).`;
      $("[data-cart-clear]")?.click();
      try { sessionStorage.removeItem("vg-panier"); } catch (err) { /* ignore */ }
      form.classList.remove("is-open");
      window.VG.activerOnglet?.("tickets");
    } else if (op.type === "ajout") {
      message = `Articles ajoutés hors ligne (${formatF(op.total)}).`;
      $("[data-cart-clear]")?.click();
      const cible = $("[data-cart-target]");
      if (cible) { cible.value = ""; cible.dispatchEvent(new Event("change")); }
      window.VG.activerOnglet?.("tickets");
    } else if (op.type === "paiement") {
      message = "Encaissement gardé hors ligne.";
      window.VG.fermerModale?.($("#pay-modal"));
    } else if (op.type === "depense") {
      message = `Dépense gardée hors ligne : ${op.motif} (${formatF(parseInt(op.montant, 10) || 0)}).`;
      form.reset();
    } else if (op.type === "cloture") {
      await ecrireMeta("session", { ...session, cloturee: true });
      message = "Clôture gardée hors ligne : elle partira au retour du réseau.";
    }
    $$("[type=submit]", form).forEach((b) => { b.classList.remove("is-loading"); b.disabled = false; });
    window.VG.toast(message, "info");
    if (submitter?.name === "imprimer") window.VG.toast("Impression impossible sans réseau.", "erreur");
    await rafraichir();
    if (enLigne()) synchroniser();
  };

  // Le bouton « Encaisser » d'un ticket créé hors ligne garde sa référence locale
  document.addEventListener("click", (e) => {
    const bouton = e.target.closest("[data-pay]");
    const form = $("[data-pay-form]");
    if (!bouton || !form) return;
    if (bouton.dataset.ref) form.dataset.ref = bouton.dataset.ref; else delete form.dataset.ref;
  }, true);

  /* ------------------------------------------------- Synchronisation */
  let enCours = false;
  const synchroniser = async ({ manuel = false } = {}) => {
    if (enCours || !config.synchroniser) return;
    const session = await sessionCourante();
    if (!session) return;
    await recupererFileServiceWorker(session);
    const ops = (await toutesOperations()).filter((o) => o.personnel_id === session.personnelId);
    if (!ops.length) { await rafraichir(); return; }
    if (!(await ping())) { await rafraichir(); if (manuel) window.VG.toast("Toujours pas de réseau.", "erreur"); return; }
    enCours = true;
    await majBandeau(`Envoi de ${ops.length} opération${ops.length > 1 ? "s" : ""}…`);
    try {
      const rep = await fetch(config.synchroniser, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": config.csrf || "" },
        body: JSON.stringify({ operations: ops.map(({ affichage, total, ordre, personnel_id, numero, ...reste }) => reste) }),
        credentials: "same-origin",
      });
      if (rep.status === 401) { await majBandeau("Reconnectez-vous pour envoyer les opérations gardées."); return; }
      if (rep.status === 403) { await majBandeau("Session expirée : rechargez la page pour envoyer les opérations."); return; }
      if (!rep.ok) throw new Error(`HTTP ${rep.status}`);
      const { resultats = [] } = await rep.json();
      const journal = (await lireMeta("journal")) || [];
      const problemes = [];
      let traitees = 0;
      for (const r of resultats) {
        if (r.statut === "ERREUR") break;
        const op = ops.find((o) => o.id === r.id);
        await supprimerOperation(r.id);
        traitees += 1;
        journal.unshift({ ...r, type: op?.type, numero: op?.numero, le: Date.now() });
        if (r.statut !== "OK") problemes.push(`${op?.numero ? `${op.numero} → n° ${r.numero_ticket ?? "?"} : ` : ""}${r.message}`);
      }
      await ecrireMeta("journal", journal.slice(0, 100));
      if (traitees) {
        window.VG.toast(`${traitees} opération${traitees > 1 ? "s" : ""} hors ligne envoyée${traitees > 1 ? "s" : ""}.`, "succes");
        problemes.forEach((p) => window.VG.toast(p, "erreur"));
        if (resultats.some((r) => r.type === "cloture" || ops.find((o) => o.id === r.id)?.type === "cloture")) {
          await ecrireMeta("session", null);
        }
        if (surCaisse && !$(".modal:not([hidden])")) setTimeout(() => location.reload(), problemes.length ? 4000 : 1200);
      }
    } catch (err) {
      pingOk = false;
    } finally {
      enCours = false;
      await rafraichir();
    }
  };

  /* -------------------------------------------------------- Démarrage */
  const demarrer = async () => {
    try {
      const session = await sessionCourante();
      const { convertis, ignores } = await recupererFileServiceWorker(session);
      if (convertis) window.VG.toast(`Réseau coupé pendant l’envoi : ${convertis} opération${convertis > 1 ? "s" : ""} gardée${convertis > 1 ? "s" : ""} hors ligne.`, "info");
      if (ignores) window.VG.toast("Une action (pointage, annulation…) n’a pas pu partir sans réseau : refaites-la quand il revient.", "erreur");
      if (new URLSearchParams(location.search).has("en_file")) history.replaceState(null, "", location.pathname + location.hash);
      await ping();
      await rafraichir();
      if (enLigne()) synchroniser();
    } catch (err) { /* IndexedDB indisponible (navigation privée) : la caisse marche en ligne seulement */ }
  };
  window.addEventListener("online", async () => { await ping(); await rafraichir(); synchroniser(); });
  window.addEventListener("offline", () => { pingOk = false; rafraichir(); });
  setInterval(async () => {
    if (document.hidden) return;
    const avant = enLigne();
    await ping();
    if (enLigne() !== avant) await rafraichir();
    if (enLigne()) synchroniser();
  }, 30000);
  window.VG.horsLigne = { synchroniser, rafraichir, operations: toutesOperations, operationDepuis };
  demarrer();
})();
