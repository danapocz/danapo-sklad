(function () {
  var SRC = "__URL__";
  function ready(f) { if (document.readyState !== "loading") f(); else document.addEventListener("DOMContentLoaded", f); }
  ready(function () {
    var cena = document.querySelector(".p-final-price-wrapper");
    if (!cena) return;                                   // jen detail produktu
    var dl = (window.dataLayer || []).filter(function (x) { return x && x.shoptet && x.shoptet.product; })[0];
    var prod = dl ? dl.shoptet.product : null;
    var kody = prod && prod.codes ? prod.codes.map(function (c) { return String(c.code); }) : [];
    var fl = document.querySelector(".p-image .flags");
    var flNove = fl && fl.querySelector(".flag-custom1"), flPouz = fl && fl.querySelector(".flag-custom2");
    fetch(SRC, { cache: "no-cache" }).then(function (r) { return r.json(); }).then(function (D) {
      var box = document.createElement("div");
      box.className = "danapo-stav";
      var vyber = document.querySelector("table.varianty-vyber, .p-variants-block, .variant-list");
      var kratky = document.querySelector(".p-short-description");
      if (vyber) vyber.parentNode.insertBefore(box, vyber);
      else if (kratky) kratky.parentNode.insertBefore(box, kratky.nextSibling);
      else cena.parentNode.insertBefore(box, cena);
      function stavKodu(k) {                             // index stavu, nebo podle příznaku karty
        if (D.k && D.k[k] !== undefined) return D.k[k];
        if (flPouz && !flNove) return 0;
        if (flNove && !flPouz) return 1;
        return null;
      }
      function vybrany() {
        if (kody.length === 1) return kody[0];
        var sp = document.querySelectorAll(".p-code span");      // viditelný kód vybrané varianty
        for (var i = 0; i < sp.length; i++) {
          if (sp[i].classList.contains("p-code-label") || sp[i].classList.contains("noDisplay")) continue;
          var t = sp[i].textContent.trim();
          if (kody.indexOf(t) >= 0) return t;
        }
        return null;
      }
      function kresli() {
        var k = vybrany(), s = null;
        if (k) s = D.t[stavKodu(k)];
        else {
          var st = {}; kody.forEach(function (c) { var i = stavKodu(c); if (i !== null) st[i] = 1; });
          var ks = Object.keys(st);
          if (ks.length === 1) s = D.t[ks[0]]; else if (ks.length > 1) s = D.m;
        }
        if (!s) { box.innerHTML = ""; return; }
        box.innerHTML = '<div style="display:flex;gap:10px;align-items:center;border:2px solid ' + s.b + ';background:' + s.b + '14;border-radius:6px;padding:9px 12px;margin:6px 0 14px;font-size:14px;line-height:1.35">' +
          '<span style="background:' + s.b + ';color:#fff;font-weight:700;border-radius:4px;padding:3px 7px;white-space:nowrap;font-size:13px">' + s.n + '</span><span>' + s.x + '</span></div>';
      }
      kresli();
      var kod = document.querySelector(".p-code");
      if (kod && window.MutationObserver) new MutationObserver(kresli).observe(kod, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["class"] });
      document.addEventListener("change", function () { setTimeout(kresli, 300); });
    }).catch(function () {});
  });
})();
