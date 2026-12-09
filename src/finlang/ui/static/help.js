/* FinLang Workbench — per-section help (SOL-112 queue item 9, made real).
 *
 * The ? chips on section titles are rendered by CSS; this wires them: click a
 * titled section to toggle its help. Copy lives here, keyed by page and title
 * prefix (matched case-insensitively). Register rules apply: "can" not "will",
 * no ensures/guarantees, and where behaviour has a cost (audit off, fuzzy
 * matching) the help says so.
 */
"use strict";
(function () {
  const HELP = {
    "index.html": {
      "ENGINE": "The engine behind every screen. The version comes from /health. “Found” means the server located the FinLang engine in the same Python installation it runs in; every run here calls it, so the Workbench and the command line run the same code.",
    },
    "run.html": {
      "YOUR FILE": "One CSV with a date, an amount and a counterparty column, in any order. Choose day-first for UK dates. For different column names or number formats, open “Number format, encoding and column mapping”. Next you choose the rules: a .fin file, a bundled starter pack, or the draft sitting in your Rules editor.",
      "RULES": "Where the rules come from. A .fin file is plain text your team writes and keeps; a bundled pack is a starting point shipped with FinLang; the draft is whatever is in the Rules screen right now, autosaved in this browser, whether or not it was ever saved to a file.",
      "CHECKS": "The audit trail records why each row got its category. Full keeps the rule, the condition it matched and what it changed, and the results table needs it to show the rule under each category. Verify checks that dates, amounts and counterparties came out exactly as they went in. Comparing loads another system's categories and checks them against FinLang's, row by row or matched on key columns. Any combination is fine; testing a rule change has its own screen because the engine won't run it alongside these.",
    },
    "rules.html": {
      "NAME": "The rule's name, exactly as it will appear in the audit trail against every row it decides. Convention: Area: Subject, for example Compliance: Offshore Jurisdictions.",
      "MATCH": "When does the rule fire? Each condition tests one field, and all conditions must be true together (AND). Want OR? That's a second rule with the other pattern. “like” is a case-insensitive wildcard match: *TESCO* means contains.",
      "SET": "What the rule does when it fires. category is the main output; flags is append-only (one word, no spaces); exclude marks a row excluded without deleting it.",
      "THE RULE": "Exactly the text Insert adds to your file; there's nothing hidden between the form and the file. Inserting also runs the whole file through the engine's parser, so a mistake is caught the moment it lands.",
      "WHAT THE ENGINE UNDERSTOOD": "Check syntax describes the conditions and actions the engine parsed. Use Test a change to see which rows your rules affect in your own file.",
    },
    "gaps.html": {
      "THE CATEGORISED OUTPUT": "Two ways in: choose raw data plus the rules to check coverage of (it categorises first, then finds what was missed), or open the disclosure and hand it a categorized.csv you saved earlier. After a categorise run, or once it has categorised your file here, the line at the top says which file and which rules the gaps are measured against.",
      "WHAT NO RULE CLAIMED": "The counterparties no rule claimed, grouped by name, with how often each appears: ×6 outranks a one-off. Tick the ones worth a rule; raise the threshold above to hide rare ones. Names discovery cannot group (blank names, or names with no Latin letters or digits) are left out, so rows can have no category without appearing here.",
      "DRAFT RULES": "Drafting options: the category the new rules should assign, a prefix for their names (so drafted rules are easy to spot later), and fuzzy or exact matching. Fuzzy writes contains-style wildcards and can merge similar counterparties into one rule.",
      "THE DRAFTS": "Proposals, not decisions. Append adds them to your Rules draft under a dated review comment; you keep, edit or delete each one there, then run again to watch the gap count fall.",
    },
    "impact.html": {
      "YOUR FILE": "The transactions both sets of rules run over. The same file goes through each, so every difference in the result comes from the rules, not the data.",
      "CURRENT RULES": "What runs today: a .fin file or a bundled pack. This is the baseline the proposed change is measured against.",
      "THE PROPOSED CHANGE": "The rules you're considering: a file, or the draft from your Rules editor. The result lists exactly which rows would change behaviour, row by row.",
      "ONE QUESTION PER RUN": "A rule-change test answers “what changes if I switch?” and expects differences. Verify expects none, and a comparison checks against an external system, so running them together would be answering three questions with one run. The engine refuses, and this screen doesn't offer them.",
    },
  };

  const page = (location.pathname.split("/").pop() || "index.html") || "index.html";
  const map = HELP[page];
  if (!map) return;

  document.querySelectorAll(".card > .t").forEach((t) => {
    const text = t.textContent.trim().toUpperCase();
    const key = Object.keys(map).find((k) => text.startsWith(k.toUpperCase()));
    if (!key) { t.classList.add("nohelp"); return; }
    t.style.cursor = "pointer";
    t.setAttribute("title", "Click for help");
    t.setAttribute("role", "button");
    t.setAttribute("aria-expanded", "false");
    t.tabIndex = 0;
    const toggle = () => {
      const existing = t.parentElement.querySelector(":scope > .helpbox");
      if (existing) { existing.remove(); t.setAttribute("aria-expanded", "false"); return; }
      const box = document.createElement("div");
      box.className = "helpbox";
      box.textContent = map[key];
      t.after(box);
      t.setAttribute("aria-expanded", "true");
    };
    t.addEventListener("click", toggle);
    t.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
  });
})();
