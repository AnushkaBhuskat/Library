document.addEventListener('DOMContentLoaded', async () => {
  await loadAdminSidebar();
  initStudentSearchAndDetails();
});

// Dynamic Admin Sidebar Loader
async function loadAdminSidebar() {
  try {
    const res = await fetch('admin-sidebar.html');
    if (!res.ok) throw new Error('Failed to load admin-sidebar.html');
    const htmlText = await res.text();
    const parser = new DOMParser();
    const doc = parser.parseFromString(htmlText, 'text/html');
    const sidebar = doc.querySelector('.sidebar');

    if (sidebar) {
      document.getElementById('sidebar-placeholder').appendChild(sidebar);

      // Active state highlight on Student Management
      const navItems = sidebar.querySelectorAll('.nav-item');
      navItems.forEach(item => {
        const href = item.getAttribute('href') || '';
        const page = item.getAttribute('data-page') || '';
        if (href.includes('student-management') || page === 'student-management') {
          item.classList.add('active');
        } else {
          item.classList.remove('active');
        }
      });

      const script = document.createElement('script');
      script.src = 'src/js/admin-sidebar.js';
      document.body.appendChild(script);
    }
  } catch (err) {
    console.error('Sidebar load failed:', err);
  }
}

// Student Search and Details Controller
function initStudentSearchAndDetails() {
  const searchInput = document.getElementById('student-search-input');
  const searchBtn = document.getElementById('btn-search-trigger');
  const editBtn = document.getElementById('btn-edit-student');
  const backBtn = document.getElementById('btn-back-nav');

  const searchResultsCard = document.getElementById('search-results-card');
  const searchResultsCount = document.getElementById('search-results-count');
  const searchResultsBody = document.getElementById('search-results-body');

  const studentContent = document.getElementById('student-content');
  const detailsFooter = document.getElementById('details-footer');
  const statusStateBox = document.getElementById('status-state-box');
  const statusMessage = document.getElementById('status-message');

  const apiBase = window.location.port === '8000' ? '' : 'https://library-backend-r5se.onrender.com';

  let currentLoadedStudentId = null;
  let currentMatches = [];
  let searchDebounceTimer = null;
  let activeSearchRequestId = 0;

  // Retrieve 'id' query parameter if redirected from table view
  const urlParams = new URLSearchParams(window.location.search);
  const initialId = urlParams.get('id');

  // Instant search-as-you-type + Button click + Enter key
  searchInput.addEventListener('input', () => {
    clearTimeout(searchDebounceTimer);
    const q = searchInput.value.trim();
    if (!q) {
      hideSearchResults();
      showStatus('Enter a College ID, Library ID, or Student Name above to view student details.');
      return;
    }
    searchDebounceTimer = setTimeout(() => {
      executeSearch(q, { silent: true });
    }, 150);
  });

  searchBtn.addEventListener('click', () => {
    clearTimeout(searchDebounceTimer);
    executeSearch(searchInput.value.trim());
  });

  searchInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      clearTimeout(searchDebounceTimer);
      executeSearch(searchInput.value.trim());
    }
  });

  // Navigation handlers
  backBtn.addEventListener('click', () => {
    window.location.href = 'student-management.html';
  });

  editBtn.addEventListener('click', () => {
    if (currentLoadedStudentId) {
      window.location.href = `update-student.html?id=${currentLoadedStudentId}`;
    }
  });

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function hideSearchResults() {
    currentMatches = [];
    if (searchResultsCard) searchResultsCard.style.display = 'none';
    if (searchResultsBody) searchResultsBody.innerHTML = '';
  }

  function renderSearchResults(students) {
    if (!searchResultsCard || !searchResultsBody) return;
    currentMatches = students || [];

    if (!currentMatches.length) {
      searchResultsCard.style.display = 'none';
      searchResultsBody.innerHTML = '';
      return;
    }

    if (searchResultsCount) {
      searchResultsCount.textContent = `${currentMatches.length} match${currentMatches.length === 1 ? '' : 'es'} found`;
    }

    searchResultsBody.innerHTML = currentMatches.map((stu, idx) => {
      const st = (stu.status || 'ACTIVE').toUpperCase();
      const statusCls = st === 'GRADUATED' ? 'search-status-graduated' : 'search-status-active';
      const isSelected = currentLoadedStudentId && String(currentLoadedStudentId) === String(stu.id);
      return `
        <tr class="${isSelected ? 'selected-row' : ''}" data-idx="${idx}">
          <td><strong>${escapeHtml(stu.name || '-')}</strong></td>
          <td><code>${escapeHtml(stu.rollNumber || '-')}</code></td>
          <td>${escapeHtml(stu.libraryCardNumber || stu.libraryNumber || '-')}</td>
          <td>${escapeHtml(stu.department || stu.class || '-')}</td>
          <td>${escapeHtml(stu.academicYear || '-')}</td>
          <td><span class="search-status-pill ${statusCls}">${escapeHtml(st)}</span></td>
          <td>
            <button type="button" class="btn-select-student" data-idx="${idx}">
              View Details
            </button>
          </td>
        </tr>
      `;
    }).join('');

    searchResultsBody.querySelectorAll('tr').forEach(tr => {
      tr.addEventListener('click', () => {
        const idx = parseInt(tr.getAttribute('data-idx'), 10);
        const chosen = currentMatches[idx];
        if (chosen) {
          renderStudentData(chosen);
          highlightSelectedRow(idx);
        }
      });
    });

    searchResultsCard.style.display = 'flex';
  }

  function highlightSelectedRow(selectedIdx) {
    if (!searchResultsBody) return;
    searchResultsBody.querySelectorAll('tr').forEach((tr, i) => {
      if (i === selectedIdx) tr.classList.add('selected-row');
      else tr.classList.remove('selected-row');
    });
  }

  async function executeSearch(query, options = {}) {
    if (!query) {
      hideSearchResults();
      showStatus('Please enter a College ID, Library ID, or Student Name to search.');
      return;
    }

    const reqId = ++activeSearchRequestId;
    if (!options.silent) setLoading(true);

    try {
      const res = await fetch(`${apiBase}/api/admin/students/search?q=${encodeURIComponent(query)}`, {
        headers: { 'Cache-Control': 'no-cache' }
      });
      if (!res.ok) throw new Error('Search failed');
      const data = await res.json();

      if (reqId !== activeSearchRequestId) return;

      const students = Array.isArray(data.students) ? data.students : [];
      if (students.length > 0) {
        renderStudentData(students[0]);
        renderSearchResults(students);
        highlightSelectedRow(0);
      } else {
        hideSearchResults();
        showStatus(`No student found matching "${query}".`);
      }
    } catch (err) {
      if (reqId !== activeSearchRequestId) return;
      console.warn('API error during search:', err);
      hideSearchResults();
      showStatus(`No student found matching "${query}".`);
    } finally {
      if (!options.silent) setLoading(false);
    }
  }

  async function loadStudentById(id) {
    setLoading(true);
    try {
      const res = await fetch(`${apiBase}/api/admin/students/${encodeURIComponent(id)}`);
      if (!res.ok) throw new Error('Record not found');
      const student = await res.json();
      renderStudentData(student);
    } catch (err) {
      console.warn('Could not fetch student by id:', err);
      showStatus(`Could not load details for student ID: ${id}`);
    } finally {
      setLoading(false);
    }
  }

  function renderStudentData(student) {
    if (!student) return;

    currentLoadedStudentId = student.id || student.rollNumber;

    document.getElementById('val-roll').textContent = student.rollNumber || '-';
    if (document.getElementById('val-library')) {
      document.getElementById('val-library').textContent = student.libraryCardNumber || '-';
    }
    document.getElementById('val-name').textContent = student.name || '-';
    document.getElementById('val-class').textContent = student.class || '-';
    document.getElementById('val-email').textContent = student.email || '-';
    document.getElementById('val-contact').textContent = student.contactNumber || student.contact || '-';
    document.getElementById('val-gender').textContent = student.gender || '-';
    document.getElementById('val-dob').textContent = student.dob || '-';
    document.getElementById('val-address').textContent = student.address || '-';

    const deptEl = document.getElementById('val-department');
    if (deptEl) deptEl.textContent = student.department || '-';
    const yrEl = document.getElementById('val-academic-year');
    if (yrEl) yrEl.textContent = student.academicYear || '-';
    const durEl = document.getElementById('val-course-duration');
    if (durEl) {
      const yrText = student.courseDuration ? `${student.courseDuration} year(s)` : '-';
      durEl.textContent = student.graduationYear ? `${yrText} (Graduates ${student.graduationYear})` : yrText;
    }
    const statusEl = document.getElementById('val-status');
    if (statusEl) {
      const st = (student.status || 'ACTIVE').toUpperCase();
      statusEl.textContent = student.graduatedAt ? `${st} (${student.graduatedAt})` : st;
      statusEl.style.fontWeight = '700';
      statusEl.style.color = st === 'GRADUATED' ? '#b45309' : (st === 'ACTIVE' ? '#15803d' : '#b91c1c');
    }

    // Show view, hide empty/loading state
    statusStateBox.style.display = 'none';
    studentContent.style.display = 'flex';
    detailsFooter.style.display = 'flex';

    loadPreservedHistory(currentLoadedStudentId);
  }

  async function loadPreservedHistory(id) {
    const section = document.getElementById('preserved-history-section');
    const summaryLine = document.getElementById('history-summary-line');
    const tbody = document.getElementById('preserved-attendance-body');
    if (!section || !tbody || !id) return;

    try {
      const res = await fetch(`${apiBase}/api/admin/students/${encodeURIComponent(id)}/history`);
      if (!res.ok) return;
      const data = await res.json();
      const att = data.attendanceHistory || [];
      const seats = data.seatReservations || [];
      const books = data.bookIssues || [];

      if (summaryLine) {
        summaryLine.textContent = `Attendance logs: ${att.length} | Seat bookings: ${seats.length} | Book issues: ${books.length}`;
      }

      if (att.length === 0) {
        tbody.innerHTML = '<tr><td colspan="5" style="padding:14px;text-align:center;color:#94a3b8;">No attendance logs recorded for this student.</td></tr>';
      } else {
        tbody.innerHTML = att.slice(0, 20).map(a => `
          <tr style="border-top:1px solid #f1f5f9;">
            <td style="padding:10px 12px;">${a.date}</td>
            <td style="padding:10px 12px;">${a.checkIn || '-'}</td>
            <td style="padding:10px 12px;">${a.checkOut || '-'}</td>
            <td style="padding:10px 12px;">${a.method || 'BARCODE'}</td>
            <td style="padding:10px 12px;">${a.status || 'PRESENT'}</td>
          </tr>
        `).join('');
      }
      section.style.display = 'block';
    } catch (err) {
      console.warn('Could not load preserved student history:', err);
    }
  }

  function showStatus(msg) {
    statusMessage.textContent = msg;
    statusStateBox.style.display = 'flex';
    studentContent.style.display = 'none';
    detailsFooter.style.display = 'none';
    const section = document.getElementById('preserved-history-section');
    if (section) section.style.display = 'none';
  }

  function setLoading(isLoading) {
    if (isLoading) {
      searchBtn.disabled = true;
      searchBtn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> <span>Searching...</span>';
    } else {
      searchBtn.disabled = false;
      searchBtn.innerHTML = '<i class="fa-solid fa-magnifying-glass"></i> <span>Search</span>';
    }
  }

  // Auto-load if ID param exists, else show prompt
  if (initialId) {
    searchInput.value = initialId;
    loadStudentById(initialId);
  } else {
    showStatus('Enter a College ID, Library ID, or Student Name above to view student details.');
  }
}