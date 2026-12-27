// Update this single URL when you upload a new Windows build to GitHub Releases.
const DOWNLOAD_URL =
  "https://github.com/satyajitshinde25/AI-Assistant/releases/latest/download/AI-Assistant-Windows.zip";
const RELEASES_URL =
  "https://github.com/satyajitshinde25/AI-Assistant/releases";

document.addEventListener("DOMContentLoaded", () => {
  // Wire all exe download buttons from one single config
  document.querySelectorAll("[data-download-exe]").forEach((el) => {
    el.setAttribute("href", DOWNLOAD_URL);
  });
  document.querySelectorAll("[data-releases-page]").forEach((el) => {
    el.setAttribute("href", RELEASES_URL);
  });

  // Mobile menu toggle
  const menuBtn = document.getElementById("menuBtn");
  const navLinks = document.getElementById("navLinks");
  if (menuBtn && navLinks) {
    menuBtn.addEventListener("click", () => navLinks.classList.toggle("open"));
  }

  // Copy-to-clipboard buttons for code blocks
  document.querySelectorAll(".copy-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pre = btn.closest(".code-block")?.querySelector("pre");
      if (!pre) return;
      try {
        await navigator.clipboard.writeText(pre.innerText);
        const orig = btn.textContent;
        btn.textContent = "Copied!";
        setTimeout(() => (btn.textContent = orig), 1500);
      } catch {
        btn.textContent = "Select & Ctrl+C";
      }
    });
  });

  // Filter tool table rows on landing page
  const toolSearch = document.getElementById("toolSearch");
  const toolTable = document.getElementById("toolTable");
  if (toolSearch && toolTable) {
    const rows = toolTable.querySelectorAll("tbody tr");
    toolSearch.addEventListener("input", () => {
      const q = toolSearch.value.trim().toLowerCase();
      rows.forEach((row) => {
        row.style.display = row.innerText.toLowerCase().includes(q) ? "" : "none";
      });
    });
  }

  // Highlight active section in docs sidebar while scrolling
  const docLinks = document.querySelectorAll(".docs-sidebar a[href^='#']");
  if (docLinks.length > 0) {
    const sections = Array.from(docLinks)
      .map((a) => document.querySelector(a.getAttribute("href")))
      .filter(Boolean);

    const onScroll = () => {
      let current = sections[0]?.id;
      for (const sec of sections) {
        if (window.scrollY + 130 >= sec.offsetTop) current = sec.id;
      }
      docLinks.forEach((a) => {
        a.classList.toggle("active", a.getAttribute("href") === `#${current}`);
      });
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }
});
