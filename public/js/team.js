// public and authenticated dual-mode initialization for team profile page

import { apiRequest, clearToken, getOptionalSession } from "./api.js";

function getInitials(fullName) {
  const parts = String(fullName || "User")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (parts.length === 0) return "U";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

document.addEventListener("DOMContentLoaded", async () => {
  const user = await getOptionalSession();
  const sidebar = document.getElementById("teamSidebar");
  const main = document.getElementById("teamMain");
  const guestActions = document.getElementById("navbarGuestActions");
  const userCluster = document.getElementById("navbarUserCluster");
  const actionBtn = document.getElementById("teamActionBtn");

  if (!user) {
    return;
  }

  if (sidebar) sidebar.classList.remove("sidebar-hidden");
  if (main) main.classList.remove("public-main");
  if (guestActions) guestActions.style.display = "none";
  if (userCluster) userCluster.style.display = "flex";
  if (actionBtn) {
    actionBtn.textContent = "Back to Dashboard";
    actionBtn.setAttribute("href", "/dashboard.html");
  }

  const avatarEl = document.getElementById("navUserAvatar");
  const nameEl = document.getElementById("navUserName");
  if (avatarEl) avatarEl.textContent = getInitials(user.full_name);
  if (nameEl) nameEl.textContent = user.full_name;

  const signOutBtn = document.getElementById("signOutBtn");
  if (signOutBtn) {
    signOutBtn.addEventListener("click", async () => {
      try {
        await apiRequest("/api/auth/logout", { method: "POST" });
      } finally {
        clearToken();
        window.location.href = "/login.html";
      }
    });
  }
});
