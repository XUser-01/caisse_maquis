/* Service worker de la caisse : cache des pages et file d'attente hors connexion.
   Version des fichiers : {{ version }} */
const VERSION = {{ version|tojson }};
const CACHE_STATIQUE = "statique-" + VERSION;
const CACHE_PAGES = "pages-v1";
const FICHIERS = {{ fichiers|tojson }};
const PAGE_HORS_LIGNE = {{ page_hors_ligne|tojson }};
const EXCLUS = {{ exclus|tojson }};
const CLE_ACCUEIL = "/__accueil__";
const DELAI_PAGE = 7000;

/* ---------- Base locale (IndexedDB) partagée avec la page ---------- */
const ouvrirBase = () => new Promise((ok, ko) => {
  // Même version et mêmes tables que js/hors_ligne.js.
  const req = indexedDB.open("vg-hors-ligne", 2);
  req.onupgradeneeded = () => {
    const base = req.result;
    if (!base.objectStoreNames.contains("file")) base.createObjectStore("file", { keyPath: "id", autoIncrement: true });
    if (!base.objectStoreNames.contains("meta")) base.createObjectStore("meta");
    if (!base.objectStoreNames.contains("operations")) base.createObjectStore("operations", { keyPath: "id" });
  };
  req.onsuccess = () => ok(req.result);
  req.onerror = () => ko(req.error);
});
const transaction = async (store, mode, action) => {
  const base = await ouvrirBase();
  return new Promise((ok, ko) => {
    const tx = base.transaction(store, mode);
    const resultat = action(tx.objectStore(store));
    tx.oncomplete = () => ok(resultat && "result" in resultat ? resultat.result : undefined);
    tx.onerror = () => ko(tx.error);
  });
};

/* ---------- Installation : on met de côté les fichiers indispensables ---------- */
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_STATIQUE)
      .then((cache) => cache.addAll([...FICHIERS, PAGE_HORS_LIGNE]))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const noms = await caches.keys();
    await Promise.all(noms.filter((n) => n.startsWith("statique-") && n !== CACHE_STATIQUE).map((n) => caches.delete(n)));
    await self.clients.claim();
  })());
});

self.addEventListener("message", (event) => {
  if (event.data === "vider-pages") event.waitUntil(caches.delete(CACHE_PAGES));
});

/* ---------- Aiguillage des requêtes ---------- */
self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  const exclu = EXCLUS.includes(url.pathname);

  if (req.method === "POST") {
    if (req.mode === "navigate" && !exclu) event.respondWith(envoyerOuMettreEnFile(event));
    return;
  }
  if (req.method !== "GET") return;
  if (url.pathname.startsWith("/static/")) { event.respondWith(cacheDabord(req)); return; }
  if (req.mode === "navigate" && !exclu) event.respondWith(reseauDabord(req));
});

/* Fichiers statiques : réponse immédiate depuis le cache, mise à jour en fond. */
async function cacheDabord(req) {
  const cache = await caches.open(CACHE_STATIQUE);
  const enCache = await cache.match(req, { ignoreSearch: true });
  const reseau = fetch(req).then((rep) => {
    if (rep.ok) cache.put(req, rep.clone());
    return rep;
  }).catch(() => null);
  return enCache || (await reseau) || new Response("", { status: 504 });
}

const avecDelai = (promesse, ms) => new Promise((ok, ko) => {
  const minuteur = setTimeout(() => ko(new Error("délai dépassé")), ms);
  promesse.then((v) => { clearTimeout(minuteur); ok(v); }, (e) => { clearTimeout(minuteur); ko(e); });
});

/* Version « hors connexion » d'une page : sans les notifications déjà vues,
   marquée avec l'heure de sa dernière mise à jour. */
async function versionCache(rep) {
  const html = (await rep.text())
    .replace(/<!--toasts-->[\s\S]*?<!--\/toasts-->/, "<!--toasts--><!--/toasts-->")
    .replace("<html ", `<html data-cache="${Date.now()}" `);
  return new Response(html, { headers: { "Content-Type": "text/html; charset=utf-8" } });
}

/* Pages : le réseau d'abord ; sans réseau, la dernière version connue. */
async function reseauDabord(req) {
  const cache = await caches.open(CACHE_PAGES);
  const url = new URL(req.url);
  try {
    const rep = await avecDelai(fetch(req), DELAI_PAGE);
    const html = (rep.headers.get("Content-Type") || "").includes("text/html");
    const finale = new URL(rep.url || req.url);
    if (rep.ok && html && !finale.searchParams.has("auto") && !EXCLUS.includes(finale.pathname)) {
      const copie = await versionCache(rep.clone());
      const cle = finale.origin + finale.pathname + finale.search;
      await cache.put(cle, copie.clone());
      if (url.pathname === "/") await cache.put(CLE_ACCUEIL, copie);
    }
    return rep;
  } catch (erreur) {
    const enCache = (await cache.match(url.origin + url.pathname + url.search))
      || (await cache.match(req, { ignoreSearch: true }))
      || (url.pathname === "/" ? await cache.match(CLE_ACCUEIL) : null);
    if (enCache) return enCache;
    return (await caches.match(PAGE_HORS_LIGNE)) || new Response("Hors connexion", { status: 503 });
  }
}

/* Formulaires : envoi normal ; sans réseau, l'opération est gardée et
   la page précédente est réaffichée. */
async function envoyerOuMettreEnFile(event) {
  const req = event.request;
  const copie = req.clone();
  try {
    return await fetch(req);
  } catch (erreur) {
    const donnees = await copie.formData();
    const corps = [];
    for (const [cle, valeur] of donnees.entries()) if (typeof valeur === "string") corps.push([cle, valeur]);
    const utilisateur = await transaction("meta", "readonly", (s) => s.get("utilisateur")).catch(() => null);
    await transaction("file", "readwrite", (s) => s.add({
      url: req.url, corps, date: Date.now(), utilisateur: utilisateur || null,
    }));
    const retour = req.referrer && new URL(req.referrer).origin === self.location.origin ? req.referrer : "/";
    const cible = new URL(retour);
    cible.searchParams.set("en_file", Date.now());
    return Response.redirect(cible.href, 303);
  }
}
