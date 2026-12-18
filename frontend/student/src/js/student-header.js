/**
 * Student Header & Universal Client-Side Local Cache (Stale-While-Revalidate)
 * Pure Browser Local Cache (Memory + sessionStorage) - No Redis.
 * Accelerates all student data requests to 0ms for instant page loading.
 */
(function (global) {
  'use strict';
  if (global.__SMART_LIB_STUDENT_LOCAL_CACHE__) return;
  global.__SMART_LIB_STUDENT_LOCAL_CACHE__ = true;

  const CACHE_PREFIX = 'lib_cache_v1_';
  const DEFAULT_TTL_MS = 45 * 1000;
  const BYPASS_PATTERNS = [
    '/api/auth/login',
    '/api/auth/logout',
    '/api/auth/me',
    '/api/student/notifications',
    '/api/student/seat-dashboard',
    '/api/student/reports',
    '/api/admin/attendance/barcode-scan',
    '/api/admin/notifications/mark-all-read',
    '/api/student/notifications/mark-all-read'
  ];

  class LocalCacheManager {
    constructor() { this.memCache = new Map(); }
    _makeKey(url) { return CACHE_PREFIX + url; }
    get(url) {
      const now = Date.now();
      if (this.memCache.has(url)) {
        const item = this.memCache.get(url);
        if (now < item.expiresAt) return item;
        this.memCache.delete(url);
      }
      try {
        const raw = sessionStorage.getItem(this._makeKey(url));
        if (raw) {
          const item = JSON.parse(raw);
          if (now < item.expiresAt) {
            this.memCache.set(url, item);
            return item;
          }
          sessionStorage.removeItem(this._makeKey(url));
        }
      } catch (_) {}
      return null;
    }
    set(url, payload, ttlMs = DEFAULT_TTL_MS) {
      const record = { payload, expiresAt: Date.now() + ttlMs, savedAt: Date.now() };
      this.memCache.set(url, record);
      try {
        sessionStorage.setItem(this._makeKey(url), JSON.stringify(record));
      } catch (_) {
        this._purgeOldest();
      }
    }
    _purgeOldest() {
      try {
        const keys = [];
        for (let i = 0; i < sessionStorage.length; i++) {
          const k = sessionStorage.key(i);
          if (k && k.startsWith(CACHE_PREFIX)) keys.push(k);
        }
        keys.slice(0, 5).forEach(k => sessionStorage.removeItem(k));
      } catch (_) {}
    }
    invalidate(urlPrefix = '') {
      for (const [key] of this.memCache.entries()) {
        if (!urlPrefix || key.includes(urlPrefix)) this.memCache.delete(key);
      }
      try {
        const toRemove = [];
        for (let i = 0; i < sessionStorage.length; i++) {
          const k = sessionStorage.key(i);
          if (k && k.startsWith(CACHE_PREFIX) && (!urlPrefix || k.includes(urlPrefix))) {
            toRemove.push(k);
          }
        }
        toRemove.forEach(k => sessionStorage.removeItem(k));
      } catch (_) {}
    }
  }

  const cache = global.SmartLibLocalCache || new LocalCacheManager();
  global.SmartLibLocalCache = cache;

  const originalFetch = global.fetch;
  if (typeof originalFetch === 'function') {
    global.fetch = async function (resource, init = {}) {
      const method = (init && init.method ? init.method.toUpperCase() : 'GET');
      const urlStr = typeof resource === 'string' ? resource : (resource && resource.url ? resource.url : '');

      if (['POST', 'PUT', 'DELETE', 'PATCH'].includes(method)) {
        if (urlStr.includes('/api/')) {
          const pathSegments = urlStr.split('?')[0].split('/').slice(0, 5).join('/');
          cache.invalidate(pathSegments);
        }
        return originalFetch.call(this, resource, init);
      }

      const isEligible = method === 'GET' &&
                         urlStr.includes('/api/') &&
                         !BYPASS_PATTERNS.some(p => urlStr.includes(p)) &&
                         (!init.headers || !init.headers['Cache-Control'] || init.headers['Cache-Control'] !== 'no-cache');

      if (isEligible) {
        const cached = cache.get(urlStr);
        if (cached && cached.payload) {
          setTimeout(() => {
            originalFetch.call(this, resource, init).then(async (freshRes) => {
              if (freshRes.ok) {
                try {
                  const clone = freshRes.clone();
                  const text = await clone.text();
                  cache.set(urlStr, {
                    bodyText: text,
                    status: freshRes.status,
                    statusText: freshRes.statusText,
                    headers: Array.from(freshRes.headers.entries())
                  });
                } catch (_) {}
              }
            }).catch(() => {});
          }, 20);

          return new Response(cached.payload.bodyText, {
            status: cached.payload.status || 200,
            statusText: cached.payload.statusText || 'OK',
            headers: new Headers(cached.payload.headers || { 'Content-Type': 'application/json' })
          });
        }
      }

      const response = await originalFetch.call(this, resource, init);

      if (isEligible && response.ok) {
        try {
          const clone = response.clone();
          const bodyText = await clone.text();
          cache.set(urlStr, {
            bodyText: bodyText,
            status: response.status,
            statusText: response.statusText,
            headers: Array.from(response.headers.entries())
          });
        } catch (_) {}
      }

      return response;
    };
  }
})(typeof window !== 'undefined' ? window : this);

function initStudentHeader() {
  if (document.querySelector('.sidebar, #sidebar-placeholder')) {
    document.body.classList.add('student-portal-shell');
  }

  const header = document.querySelector('header');
  if (header) {
    header.classList.add('unified-topbar');

    // 1. Remove legacy inline topbar logout buttons to avoid duplicate prompts
    const logoutBtns = header.querySelectorAll('.mobile-logout-btn, #mobile-logout-btn');
    logoutBtns.forEach(btn => btn.remove());

    // 1b. Ensure unified left container with mobile logout button
    let leftWrap = header.querySelector('.unified-topbar-left');
    if (!leftWrap) {
      leftWrap = document.createElement('div');
      leftWrap.className = 'unified-topbar-left';
      header.prepend(leftWrap);
    } else {
      header.prepend(leftWrap);
    }

    if (!leftWrap.querySelector('.mobile-topbar-logout-btn')) {
      const mobileLogoutBtn = document.createElement('button');
      mobileLogoutBtn.type = 'button';
      mobileLogoutBtn.className = 'mobile-topbar-logout-btn';
      mobileLogoutBtn.title = 'Logout';
      mobileLogoutBtn.setAttribute('aria-label', 'Logout');
      mobileLogoutBtn.innerHTML = '<i class="fa-solid fa-arrow-right-from-bracket" aria-hidden="true"></i>';
      mobileLogoutBtn.addEventListener('click', (e) => {
        e.preventDefault();
        if (!confirm('Are you sure you want to log out?')) return;
        if (typeof window.performStudentLogout === 'function') {
          window.performStudentLogout();
          return;
        }
        localStorage.removeItem('access_token');
        localStorage.removeItem('user_info');
        localStorage.removeItem('student_info');
        document.cookie = 'access_token=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT;';
        document.cookie = 'cetguru_access_token=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT;';
        window.location.href = window.location.pathname.includes('/student/') ? '../index.html' : 'index.html';
      });
      leftWrap.prepend(mobileLogoutBtn);
    }

    // 2. Ensure container .student-header-actions exists
    let actions = header.querySelector('.student-header-actions');
    if (!actions) {
      actions = header.querySelector('.header-right, .topbar-right, .header-actions');
      if (!actions) {
        // Handle notifications.html inline flex wrapper holding bell + profile
        const bellProbe = header.querySelector('[title="Notifications"], .notification-btn, .notif-btn');
        if (bellProbe && bellProbe.parentElement && bellProbe.parentElement !== header) {
          actions = bellProbe.parentElement;
        }
      }
      if (actions) {
        actions.classList.add('student-header-actions');
      } else {
        actions = document.createElement('div');
        actions.className = 'student-header-actions';
        header.appendChild(actions);
      }
    }
    header.appendChild(actions);

    // 3. Find or normalize notification control and profile control
    let notificationControl = header.querySelector(
      '.student-header-notification, .notification-btn, .notification-wrapper, .notification-box, .bell-btn, .notif-btn, .icon-btn, [title="Notifications"], [onclick*="notifications.html"]'
    );
    let profileControl = header.querySelector(
      '.student-header-profile, .user-profile, .student-profile, .user-profile-chip, [onclick*="profile.html"], [href*="profile.html"]'
    );

    if (notificationControl && notificationControl.closest('header') === header) {
      actions.appendChild(notificationControl);
      notificationControl.classList.add('student-header-notification');
      notificationControl.setAttribute('title', 'Notifications');
      normalizeStudentNotification(notificationControl);
      if (!notificationControl.dataset.notifBound) {
        notificationControl.dataset.notifBound = 'true';
        notificationControl.addEventListener('click', (e) => {
          if (notificationControl.tagName !== 'A') {
            e.preventDefault();
            window.location.href = 'notifications.html';
          }
        });
      }
    } else {
      notificationControl = document.createElement('a');
      notificationControl.href = 'notifications.html';
      notificationControl.className = 'student-header-notification';
      notificationControl.title = 'Notifications';
      notificationControl.innerHTML = `
        <i class="fa-regular fa-bell" aria-hidden="true"></i>
        <span class="student-header-badge" style="display: none;"></span>`;
      actions.prepend(notificationControl);
    }

    if (profileControl && profileControl.closest('header') === header) {
      actions.appendChild(profileControl);
      profileControl.classList.add('student-header-profile');
      profileControl.setAttribute('title', 'View Profile');
      normalizeStudentProfile(profileControl);
      if (profileControl.tagName !== 'A' && !profileControl.getAttribute('onclick')) {
        profileControl.addEventListener('click', () => {
          window.location.href = 'profile.html';
        });
      }
    } else {
      profileControl = document.createElement('a');
      profileControl.href = 'profile.html';
      profileControl.className = 'student-header-profile';
      profileControl.title = 'View Profile';
      profileControl.innerHTML = `
        <span class="student-profile-avatar"><i class="fa-solid fa-user" aria-hidden="true"></i></span>
        <span class="student-profile-name" id="student-name">Student</span>
        <i class="fa-solid fa-chevron-down" aria-hidden="true"></i>`;
      actions.appendChild(profileControl);
    }
  }

  fetchAndPopulateStudentProfile();
}

function normalizeStudentNotification(notificationEl) {
  const existingBadge = notificationEl.querySelector('.student-header-badge, .notification-badge, .badge, .notif-badge, #notifBadge, #notif-badge, #student-notif-count')
    || notificationEl.querySelector('span');
  if (existingBadge) {
    existingBadge.classList.add('student-header-badge');
    existingBadge.removeAttribute('style');
    const num = parseInt(existingBadge.textContent.trim(), 10);
    if (!num || num <= 0) {
      existingBadge.textContent = '';
      existingBadge.style.display = 'none';
    }
  }
  notificationEl.innerHTML = `
    <i class="fa-regular fa-bell" aria-hidden="true"></i>
    ${existingBadge ? existingBadge.outerHTML : '<span class="student-header-badge" style="display: none;"></span>'}`;
}

function normalizeStudentProfile(profileEl) {
  const existingImg = profileEl.querySelector('#student-avatar, img');
  const existingAvatar = profileEl.querySelector('.student-profile-avatar, .user-avatar-circle, .chip-avatar, #avatar-fallback, #avatarBox');
  if (existingImg && existingImg.tagName === 'IMG') {
    existingImg.style.display = 'none';
  }
  if (existingAvatar) {
    existingAvatar.className = 'student-profile-avatar';
    existingAvatar.innerHTML = '<i class="fa-solid fa-user" aria-hidden="true"></i>';
  } else {
    profileEl.insertAdjacentHTML('afterbegin', '<span class="student-profile-avatar"><i class="fa-solid fa-user" aria-hidden="true"></i></span>');
  }

  const nameEl = profileEl.querySelector('#headerStudentName, #student-name, .user-name, .chip-name, .student-profile-name');
  if (nameEl) {
    nameEl.classList.add('student-profile-name');
    nameEl.removeAttribute('style');
  }

  // Ensure chevron-down icon matches admin screenshot
  const oldRightChevron = profileEl.querySelector('.fa-chevron-right');
  if (oldRightChevron) oldRightChevron.remove();

  const existingChevron = profileEl.querySelector('.fa-chevron-down, .profile-chevron');
  if (!existingChevron) {
    profileEl.insertAdjacentHTML('beforeend', '<i class="fa-solid fa-chevron-down" aria-hidden="true"></i>');
  }
}

document.addEventListener('DOMContentLoaded', initStudentHeader);

function populateStudentHeaderInfo(userData = null) {
  try {
    let user = userData;
    if (!user) {
      const rawUser = localStorage.getItem('user_info') || sessionStorage.getItem('user_info');
      const rawStudent = localStorage.getItem('student_info');
      if (rawUser) {
        try { user = JSON.parse(rawUser); } catch (e) {}
      }
      if (!user && rawStudent) {
        try { user = JSON.parse(rawStudent); } catch (e) {}
      }
    }

    const nameStr = (user && (user.name || user.full_name || user.student_name)) ? (user.name || user.full_name || user.student_name) : 'Student';
    const roleStr = (user && (user.class_name || user.class || user.role || user.department)) ? (user.class_name || user.class || user.role || user.department) : 'B.Tech Student';

    // 1. Name selectors across student pages
    const nameSelectors = [
      '#headerStudentName',
      '#student-name',
      '#user-name',
      '#greeting-name',
      '#student-username',
      '#heroStudentName',
      '.user-name',
      '.chip-name',
      '.student-profile-name',
      '.student-name'
    ];
    document.querySelectorAll(nameSelectors.join(',')).forEach(el => {
      el.textContent = nameStr;
    });

    // 2. Role selectors (for body hero / profile pages; topbar hides role via CSS)
    const roleSelectors = [
      '#headerStudentRole',
      '#student-role',
      '.user-role',
      '.chip-role',
      '.student-role'
    ];
    document.querySelectorAll(roleSelectors.join(',')).forEach(el => {
      el.textContent = roleStr;
    });

    // Keep topbar avatar consistent with the screenshot (blue circle + user icon)
    document.querySelectorAll('header .student-profile-avatar').forEach(el => {
      if (!el.querySelector('i')) {
        el.innerHTML = '<i class="fa-solid fa-user" aria-hidden="true"></i>';
      }
    });

    if (user && !localStorage.getItem('user_info')) {
      localStorage.setItem('user_info', JSON.stringify(user));
    }
  } catch (err) {
    console.warn('Student header info error:', err);
  }
}

window.populateStudentHeaderInfo = populateStudentHeaderInfo;

async function fetchAndPopulateStudentProfile() {
  populateStudentHeaderInfo();
  try {
    const apiBase = window.location.port === '8000' ? '' : 'https://library-backend-r5se.onrender.com';
    const token = localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
    let currentUser = null;

    if (token) {
      const res = await fetch(`${apiBase}/api/auth/me`, {
        headers: {
          Authorization: `Bearer ${token}`,
          'Cache-Control': 'no-cache'
        }
      });
      if (res.status === 403) {
        localStorage.removeItem('access_token');
        localStorage.removeItem('user_info');
        localStorage.removeItem('student_info');
        sessionStorage.clear();
        document.cookie = 'access_token=; path=/; max-age=0';
        const inStudentFolder = window.location.pathname.includes('/student/');
        window.location.href = inStudentFolder ? '../index.html?deactivated=1' : 'index.html?deactivated=1';
        return;
      }
      if (res.ok) {
        const data = await res.json();
        if (data && (data.user || data.name)) {
          currentUser = data.user || data;
        }
      }
    }

    if (!currentUser) {
      // Fallback to seat-dashboard DB profile if user_info wasn't set via token
      const rawUser = localStorage.getItem('user_info') || sessionStorage.getItem('user_info');
      let stored = null;
      try { stored = rawUser ? JSON.parse(rawUser) : null; } catch (_) {}
      const hdrs = { 'Cache-Control': 'no-cache' };
      if (stored && stored.id) hdrs['X-User-Id'] = String(stored.id);
      if (stored && stored.email) hdrs['X-User-Email'] = String(stored.email);

      const dashRes = await fetch(`${apiBase}/api/student/seat-dashboard`, { headers: hdrs });
      if (dashRes.ok) {
        const dashData = await dashRes.json();
        if (dashData && dashData.user && dashData.user.name) {
          currentUser = dashData.user;
        }
      }
    }

    if (currentUser) {
      localStorage.setItem('user_info', JSON.stringify(currentUser));
      localStorage.setItem('student_info', JSON.stringify(currentUser));
      populateStudentHeaderInfo(currentUser);
    }

    // Dynamic Student Notification Badge from Database API
    try {
      const notifHeaders = { 'Cache-Control': 'no-cache' };
      if (token) notifHeaders['Authorization'] = `Bearer ${token}`;
      if (currentUser && currentUser.id) notifHeaders['X-User-Id'] = String(currentUser.id);
      const userQuery = currentUser && currentUser.id ? `?user_id=${encodeURIComponent(currentUser.id)}` : '';
      const notifRes = await fetch(`${apiBase}/api/student/notifications${userQuery}`, {
        headers: notifHeaders
      });
      if (notifRes.ok) {
        const notifData = await notifRes.json();
        const cnt = notifData.unreadCount !== undefined ? notifData.unreadCount : 0;
        document.querySelectorAll('.student-header-badge, .notification-badge, .notif-badge').forEach(badge => {
          if (cnt > 0) {
            badge.textContent = cnt > 99 ? '99+' : cnt;
            badge.style.display = 'inline-flex';
          } else {
            badge.textContent = '';
            badge.style.display = 'none';
          }
        });
      }
    } catch (e) {}
  } catch (e) {
    // Keep local fallback
  }
}
