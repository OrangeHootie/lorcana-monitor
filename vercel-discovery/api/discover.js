// Standalone discovery endpoint; deployment not yet configured.
const sources = [
  "https://www.tcgsniper.nl/product/357543-disney-lorcana-into-the-inkdark-collector-booster-display",
  "https://restockhero.eu/en/price-comparison/disney-lorcana/into-the-inkdark-collector-booster-box-922981",
  "https://cardcosmos.de/en-eu/collections/disney-lorcana-set-15-into-the-inklands",
  "https://keepseven.de/product/disney-lorcana-into-the-inkdark-collector-display-12-boosters-englisch/",
  "https://card-pulse.org/en/blog/into-the-inkdark-preorder-prices-collector-booster/",
  "https://restockhero.eu/preisvergleich/disney-lorcana/into-the-inkdark-collector-display-922981",
  "https://keepseven.de/product-category/pre-order/",
  "https://cardcosmos.nl/collections/disney-lorcana-set-15-in-de-donkere-inkt",
  "https://lorcanaplayer.com/product/into-the-inkdark-collector-booster-box/",
  "https://mtcg.app/en/blog/into-the-inkdark-illustrious-cards",
  "https://cardcosmos.nl/products/disney-lorcana-into-the-inklands-collector-booster-box-engels",
  "https://keepseven.de/product-category/expansions-disney-lorcana/in-die-dunkeltinte-into-the-inkdark/",
  "https://business.cardsandtoys.de/Ravensburger__Display"
];
module.exports = async function(req,res) {
 if (req.method !== "GET") return res.status(405).end();
 const results = await Promise.all(sources.map(async url => {
  const checked_at = new Date().toISOString();
  try {
   const r = await fetch(url,{redirect:"error",signal:AbortSignal.timeout(6000)});
   if (!r.ok) return {url,checked_at,status:r.status};
   const html = (await r.text()).slice(0,1000000);
   const links = [...html.matchAll(/href=["']([^"']+)["']/gi)].map(m=>m[1]);
   const candidates = [...new Set(links.flatMap(link=>{
    try {const u=new URL(link,url);return u.protocol==="https:" && u.hostname===new URL(url).hostname && /inkdark|dunkeltinte|donkere-inkt/i.test(u.pathname) && /collector|sammler/i.test(u.pathname) ? [u.href] : [];}catch{return [];}
   }))].slice(0,20);
   return {url,checked_at,candidates,status:"reached"};
  } catch(e) {return {url,checked_at,status:"error",error:e.name};}
 }));
 return res.status(200).json({source:"vercel-discovery",checked_at:new Date().toISOString(),results});
};
