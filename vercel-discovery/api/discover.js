const sources = require("../sources.json");

const setSlug = /(?:inkdark|dunkeltinte|donkere-inkt|encre-?sombre)/i;
const collectorDisplay = /(?:collector|sammler)(?:-boosters?)?-(?:box|display)|(?:display|boite|présentoir)(?:-de)?(?:-boosters?)?-collector/i;
const productOrComparisonRoute = /\/(?:products?|price-comparison|preisvergleich)\/[^/]+\/?$/i;

function candidateUrl(link, source) {
 const url = new URL(link, source);
 if (url.protocol !== "https:" || url.host !== source.host || url.username || url.password) return null;
 if (url.search || !productOrComparisonRoute.test(url.pathname)) return null;
 if (!setSlug.test(url.pathname) || !collectorDisplay.test(url.pathname)) return null;
 url.hash = "";
 return url.href;
}

module.exports = async function(req, res) {
 if (req.method !== "GET") return res.status(405).end();
 const results = await Promise.all(sources.map(async url => {
  const checked_at = new Date().toISOString();
  try {
   const r = await fetch(url, {redirect: "error", signal: AbortSignal.timeout(6000)});
   if (!r.ok) return {url, checked_at, status: r.status};
   const html = (await r.text()).slice(0, 1000000);
   const source = new URL(url);
   const links = [...html.matchAll(/href=["']([^"']+)["']/gi)].map(match => match[1]);
   const candidates = [...new Set(links.flatMap(link => {
    try {
     const candidate = candidateUrl(link, source);
     return candidate ? [candidate] : [];
    } catch {
     return [];
    }
   }))].slice(0, 20);
   return {url, checked_at, candidates, status: "reached"};
  } catch (error) {
   return {url, checked_at, status: "error", error: error.name};
  }
 }));
 return res.status(200).json({source: "vercel-discovery", checked_at: new Date().toISOString(), results});
};
