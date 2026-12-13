const $ = selector => document.querySelector(selector);
const $$ = selector => [...document.querySelectorAll(selector)];

const state = { students: [], faculty: [], courses: [], user: null, selectedCourse: "" };
const editing = { student: null, faculty: null, course: null };
const att = { date: "", status: new Map(), selected: new Set(), dirty: new Set() };

function localISODate(d = new Date()) {
  const pad = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}
$("#attendanceDate").value = localISODate();

function esc(value) { return String(value ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c])); }
function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.add("show");
  clearTimeout(window.toastTimer);
  window.toastTimer = setTimeout(() => element.classList.remove("show"), 3000);
}

async function api(url, options = {}) {
  const response = await fetch("/api" + url, {
    credentials: "same-origin",
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) }
  });
  const isJson = (response.headers.get("content-type") || "").includes("application/json");
  const data = isJson ? await response.json().catch(() => ({})) : {};
  if (!isJson) throw new Error("The server API did not respond. The site must be running server.py (static hosts such as GitHub Pages or Netlify cannot run it).");
  if (response.status === 401 && !url.startsWith("/login") && !url.startsWith("/me")) {
    showLogin("Your session expired. Please sign in again.");
    throw new Error(data.message || "Please log in again.");
  }
  if (!response.ok) throw new Error(data.message || `Request failed (${response.status})`);
  return data;
}
const send = (method, url, body) => api(url, { method, body: JSON.stringify(body) });
const formData = form => Object.fromEntries(new FormData(form));

/* ---------------- login / session ---------------- */
function showLogin(message = "") {
  state.user = null;
  $("#loginView").classList.remove("hidden");
  $("#appView").classList.add("hidden");
  $("#loginMessage").textContent = message;
  $("#loginPassword").value = "";
}
function showApp(user) {
  state.user = user;
  const name = user.fullName || user.username;
  $("#adminName").textContent = name;
  $("#welcomeName").textContent = name;
  $("#accountName").textContent = `${name} (${user.username})`;
  $("#loginView").classList.add("hidden");
  $("#appView").classList.remove("hidden");
  openPage("dashboard");
}
async function initializeUI() {
  try {
    await api("/health");
    const session = await api("/me");
    session.loggedIn ? showApp(session) : showLogin();
  } catch (error) {
    showLogin(error.message.startsWith("The server API") ? error.message : "Cannot reach the server. Check that the app is running, then reload.");
    console.error("Startup check failed:", error);
  }
}

$("#togglePw").addEventListener("click", () => {
  const input = $("#loginPassword");
  const show = input.type === "password";
  input.type = show ? "text" : "password";
  $("#togglePw").textContent = show ? "Hide" : "Show";
});
$("#loginForm").addEventListener("submit", async event => {
  event.preventDefault();
  const button = $("#loginBtn");
  button.disabled = true; button.textContent = "Signing in…";
  try {
    const result = await send("POST", "/login", formData(event.target));
    const check = await api("/me");
    if (!check.loggedIn) { $("#loginMessage").textContent = "Password accepted, but your browser did not keep the session cookie. Enable cookies and open the site over https."; return; }
    $("#loginMessage").textContent = "";
    showApp(result);
  } catch (error) { $("#loginMessage").textContent = error.message; $("#loginPassword").value = ""; }
  finally { button.disabled = false; button.textContent = "Sign in"; }
});
$("#logoutBtn").addEventListener("click", async () => {
  try { await api("/logout", { method: "POST" }); } catch (error) { console.error(error); }
  showLogin();
});

$("#passwordForm").addEventListener("submit", async event => {
  event.preventDefault();
  const form = formData(event.target);
  const message = $("#passwordMessage");
  message.style.color = "";
  if (form.new_password !== form.confirm_password) { message.textContent = "New password and confirmation do not match."; return; }
  try {
    await send("POST", "/change-password", { current_password: form.current_password, new_password: form.new_password });
    event.target.reset();
    message.textContent = "";
    toast("Password changed successfully.");
  } catch (error) { message.textContent = error.message; }
});

/* ---------------- navigation ---------------- */
$$(".nav").forEach(button => button.addEventListener("click", () => openPage(button.dataset.page)));
function openPage(page) {
  $$(".nav").forEach(button => button.classList.toggle("active", button.dataset.page === page));
  $$(".page").forEach(section => section.classList.add("hidden"));
  $("#" + page + "Page").classList.remove("hidden");
  $("#pageTitle").textContent = page[0].toUpperCase() + page.slice(1);
  if (page === "dashboard") loadDashboard();
  if (page === "students") loadStudents();
  if (page === "faculty") loadFaculty();
  if (page === "courses") loadCourses();
  if (page === "attendance") openAttendance();
}
async function loadDashboard() {
  try {
    const data = await api("/dashboard");
    $("#studentCount").textContent = data.students;
    $("#facultyCount").textContent = data.faculty;
    $("#courseCount").textContent = data.courses;
    $("#activeCourseCount").textContent = `${data.activeCourses} active`;
    $("#presentCount").textContent = data.presentToday;
    $("#absentCount").textContent = `${data.absentToday} absent`;
  } catch (error) { toast(error.message); }
}
function toggleForm(selector, visible) { $(selector).classList.toggle("hidden", !visible); }
function fillForm(form, values) {
  [...form.elements].forEach(el => { if (el.name && values[el.name] !== undefined) el.value = values[el.name] ?? ""; });
}
function openForm(wrapSel, formSel) {
  toggleForm(wrapSel, true);
  $(wrapSel).scrollIntoView({ behavior: "smooth", block: "start" });
  const first = $(formSel).querySelector("input"); if (first) first.focus({ preventScroll: true });
}

/* ---------------- students ---------------- */
function resetStudentForm() {
  editing.student = null;
  $("#studentForm").reset();
  $("#studentFormTitle").textContent = "Add Student";
  $("#studentSaveBtn").textContent = "Save Student";
}
$("#addStudentBtn").addEventListener("click", () => { resetStudentForm(); openForm("#studentFormWrap", "#studentForm"); });
$("#cancelStudent").addEventListener("click", () => { resetStudentForm(); toggleForm("#studentFormWrap", false); });
function editStudent(id) {
  const student = state.students.find(s => s.id === id);
  if (!student) return;
  resetStudentForm();
  editing.student = id;
  fillForm($("#studentForm"), student);
  $("#studentFormTitle").textContent = `Edit Student — ${student.roll_no}`;
  $("#studentSaveBtn").textContent = "Update Student";
  openForm("#studentFormWrap", "#studentForm");
}
$("#studentForm").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    if (editing.student) { await send("PUT", "/students/" + editing.student, formData(event.target)); toast("Student updated successfully."); }
    else { await send("POST", "/students", formData(event.target)); toast("Student added successfully."); }
    resetStudentForm(); toggleForm("#studentFormWrap", false);
    await loadStudents(); loadDashboard();
  } catch (error) { toast(error.message); }
});
async function loadStudents() {
  try {
    state.students = await api("/students");
    renderStudents();
    if (!$("#attendancePage").classList.contains("hidden")) { populateAttFilters(); renderAttendanceTable(); }
  } catch (error) { toast(error.message); }
}
function renderStudents() {
  const query = $("#studentSearch").value.trim().toLowerCase();
  const rows = state.students.filter(s => (s.name + " " + s.roll_no).toLowerCase().includes(query));
  $("#studentsBody").innerHTML = rows.length ? rows.map(s => `<tr><td>${esc(s.roll_no)}</td><td>${esc(s.name)}</td><td>${esc(s.email)}</td><td>${esc(s.department)}</td><td>${esc(s.year_level)}</td><td><div class="cell-actions"><button class="btn-edit" data-action="edit-student" data-id="${s.id}">Edit</button><button class="action-delete" data-action="delete-student" data-id="${s.id}">Delete</button></div></td></tr>`).join("") : '<tr><td colspan="6">No student records found.</td></tr>';
}
$("#studentSearch").addEventListener("input", renderStudents);
async function deleteStudent(id) {
  if (!confirm("Delete this student and their attendance records?")) return;
  try { await api("/students/" + id, { method: "DELETE" }); toast("Student deleted."); if (editing.student === id) { resetStudentForm(); toggleForm("#studentFormWrap", false); } await loadStudents(); loadDashboard(); }
  catch (error) { toast(error.message); }
}

/* ---------------- faculty ---------------- */
function resetFacultyForm() {
  editing.faculty = null;
  $("#facultyForm").reset();
  $("#facultyFormTitle").textContent = "Add Faculty";
  $("#facultySaveBtn").textContent = "Save Faculty";
}
$("#addFacultyBtn").addEventListener("click", () => { resetFacultyForm(); openForm("#facultyFormWrap", "#facultyForm"); });
$("#cancelFaculty").addEventListener("click", () => { resetFacultyForm(); toggleForm("#facultyFormWrap", false); });
function editFaculty(id) {
  const item = state.faculty.find(f => f.id === id);
  if (!item) return;
  resetFacultyForm();
  editing.faculty = id;
  fillForm($("#facultyForm"), item);
  $("#facultyFormTitle").textContent = `Edit Faculty — ${item.name}`;
  $("#facultySaveBtn").textContent = "Update Faculty";
  openForm("#facultyFormWrap", "#facultyForm");
}
$("#facultyForm").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    if (editing.faculty) { await send("PUT", "/faculty/" + editing.faculty, formData(event.target)); toast("Faculty updated successfully."); }
    else { await send("POST", "/faculty", formData(event.target)); toast("Faculty added."); }
    resetFacultyForm(); toggleForm("#facultyFormWrap", false);
    await loadFaculty(); loadDashboard();
  } catch (error) { toast(error.message); }
});
async function loadFaculty() {
  try {
    state.faculty = await api("/faculty");
    $("#facultyBody").innerHTML = state.faculty.length ? state.faculty.map(f => `<tr><td>${esc(f.name)}</td><td>${esc(f.email)}</td><td>${esc(f.subject)}</td><td>${esc(f.phone)}</td><td>${esc(f.course_codes || "—")}</td><td><div class="cell-actions"><button class="btn-edit" data-action="edit-faculty" data-id="${f.id}">Edit</button><button class="action-delete" data-action="delete-faculty" data-id="${f.id}">Delete</button></div></td></tr>`).join("") : '<tr><td colspan="6">No faculty records found.</td></tr>';
  } catch (error) { toast(error.message); }
}
async function deleteFaculty(id) {
  const item = state.faculty.find(f => f.id === id);
  const extra = item && item.course_count ? `\n\nThey currently teach ${item.course_count} course(s) (${item.course_codes}); those courses will become unassigned.` : "";
  if (!confirm("Delete this faculty record?" + extra)) return;
  try { const r = await api("/faculty/" + id, { method: "DELETE" }); toast(r.message); if (editing.faculty === id) { resetFacultyForm(); toggleForm("#facultyFormWrap", false); } await loadFaculty(); loadDashboard(); }
  catch (error) { toast(error.message); }
}

/* ---------------- courses ---------------- */
function resetCourseForm() {
  editing.course = null;
  $("#courseForm").reset();
  $("#courseFormTitle").textContent = "Add Course";
  $("#courseSaveBtn").textContent = "Save Course";
}
function fillFacultyOptions() {
  $("#courseFaculty").innerHTML = '<option value="">Teacher: not assigned</option>' + state.faculty.map(f => `<option value="${f.id}">${esc(f.name)} — ${esc(f.subject)}</option>`).join("");
}
$("#addCourseBtn").addEventListener("click", () => { resetCourseForm(); openForm("#courseFormWrap", "#courseForm"); });
$("#cancelCourse").addEventListener("click", () => { resetCourseForm(); toggleForm("#courseFormWrap", false); });
function editCourse(id) {
  const course = state.courses.find(c => c.id === id);
  if (!course) return;
  resetCourseForm();
  editing.course = id;
  fillForm($("#courseForm"), { ...course, faculty_id: course.faculty_id ?? "", is_active: String(course.is_active) });
  $("#courseFormTitle").textContent = `Edit Course — ${course.course_code}`;
  $("#courseSaveBtn").textContent = "Update Course";
  openForm("#courseFormWrap", "#courseForm");
}
$("#courseForm").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    const keep = editing.course;
    if (editing.course) { await send("PUT", "/courses/" + editing.course, formData(event.target)); toast("Course updated successfully."); }
    else { await send("POST", "/courses", formData(event.target)); toast("Course added."); }
    resetCourseForm(); toggleForm("#courseFormWrap", false);
    await loadCourses(keep ? String(keep) : undefined); loadDashboard();
  } catch (error) { toast(error.message); }
});
async function loadCourses(selectId) {
  try {
    [state.faculty, state.courses] = await Promise.all([api("/faculty"), api("/courses")]);
    fillFacultyOptions();
    if (selectId !== undefined) state.selectedCourse = selectId;
    if (!state.courses.some(c => String(c.id) === String(state.selectedCourse))) state.selectedCourse = "";
    $("#courseSelect").innerHTML = '<option value="">Select a course to see its teacher…</option>' + state.courses.map(c => `<option value="${c.id}">${esc(c.course_code)} — ${esc(c.course_name)}${c.is_active ? "" : " (Inactive)"}</option>`).join("");
    renderCourses();
    showCourseDetail(state.selectedCourse);
  } catch (error) { toast(error.message); }
}
function renderCourses() {
  const filter = $("#courseStatusFilter").value;
  const rows = state.courses.filter(c => filter === "all" || (filter === "active") === Boolean(c.is_active));
  $("#coursesBody").innerHTML = rows.length ? rows.map(c => `<tr class="row-click ${String(c.id) === String(state.selectedCourse) ? "row-selected" : ""}" data-course="${c.id}"><td>${esc(c.course_code)}</td><td>${esc(c.course_name)}</td><td>${esc(c.duration)}</td><td>${c.faculty_id ? esc(c.faculty_name) : '<span class="muted">Not assigned</span>'}</td><td>${statusBadge(c)}</td><td><div class="cell-actions"><button class="btn-edit" data-action="edit-course" data-id="${c.id}">Edit</button><button class="action-delete" data-action="delete-course" data-id="${c.id}">Delete</button></div></td></tr>`).join("") : '<tr><td colspan="6">No courses found.</td></tr>';
}
function statusBadge(course) { return course.is_active ? '<span class="badge active">Active</span>' : '<span class="badge inactive">Inactive</span>'; }
function showCourseDetail(id) {
  state.selectedCourse = id ? String(id) : "";
  $("#courseSelect").value = state.selectedCourse;
  $$("#coursesBody tr[data-course]").forEach(row => row.classList.toggle("row-selected", row.dataset.course === state.selectedCourse));
  const c = state.courses.find(x => String(x.id) === state.selectedCourse);
  if (!c) { $("#courseDetail").innerHTML = '<p class="muted">Choose a course above (or click a row in the table) to see its status and teacher details.</p>'; return; }
  const teacher = c.faculty_id
    ? `<dl><dt>Name</dt><dd>${esc(c.faculty_name)}</dd><dt>Subject</dt><dd>${esc(c.faculty_subject)}</dd><dt>Email</dt><dd>${c.faculty_email ? `<a href="mailto:${esc(c.faculty_email)}">${esc(c.faculty_email)}</a>` : "—"}</dd><dt>Phone</dt><dd>${c.faculty_phone ? `<a href="tel:${esc(c.faculty_phone)}">${esc(c.faculty_phone)}</a>` : "—"}</dd></dl>`
    : `<p class="muted">No teacher is assigned to this course yet.</p><button class="btn-edit" data-action="edit-course" data-id="${c.id}">Assign a teacher</button>`;
  $("#courseDetail").innerHTML = `<div class="detail-grid">
    <div class="detail-card"><h4>Course ${statusBadge(c)}</h4><dl><dt>Code</dt><dd>${esc(c.course_code)}</dd><dt>Name</dt><dd>${esc(c.course_name)}</dd><dt>Duration</dt><dd>${esc(c.duration) || "—"}</dd><dt>Status</dt><dd>${c.is_active ? "Active" : "Inactive"}</dd></dl></div>
    <div class="detail-card"><h4>Teacher</h4>${teacher}</div></div>`;
}
$("#courseSelect").addEventListener("change", event => showCourseDetail(event.target.value));
$("#courseStatusFilter").addEventListener("change", renderCourses);
async function deleteCourse(id) {
  if (!confirm("Delete this course?")) return;
  try { await api("/courses/" + id, { method: "DELETE" }); toast("Course deleted."); if (editing.course === id) { resetCourseForm(); toggleForm("#courseFormWrap", false); } await loadCourses(); loadDashboard(); }
  catch (error) { toast(error.message); }
}

/* ---------------- attendance ---------------- */
async function openAttendance() {
  await loadStudents();
  populateAttFilters();
  await loadAttendanceDay($("#attendanceDate").value || localISODate());
  loadAttendanceHistory();
}
function populateAttFilters() {
  const fill = (sel, values) => {
    const current = $(sel).value;
    $(sel).innerHTML = '<option value="">All</option>' + [...new Set(values.filter(Boolean))].sort().map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
    $(sel).value = [...$(sel).options].some(o => o.value === current) ? current : "";
  };
  fill("#attDept", state.students.map(s => s.department));
  fill("#attYear", state.students.map(s => s.year_level));
}
function visibleAttStudents() {
  const dept = $("#attDept").value, year = $("#attYear").value, query = $("#attSearch").value.trim().toLowerCase();
  return state.students
    .filter(s => (!dept || s.department === dept) && (!year || s.year_level === year) && (s.name + " " + s.roll_no).toLowerCase().includes(query))
    .sort((a, b) => a.roll_no.localeCompare(b.roll_no, undefined, { numeric: true }));
}
async function loadAttendanceDay(date) {
  try {
    const rows = await api("/attendance?date=" + encodeURIComponent(date));
    att.date = date;
    att.status = new Map(rows.map(r => [r.student_id, r.status]));
    att.selected.clear(); att.dirty.clear();
    renderAttendanceTable();
  } catch (error) { toast(error.message); }
}
function renderAttendanceTable() {
  const rows = visibleAttStudents();
  const visibleIds = new Set(rows.map(s => s.id));
  att.selected.forEach(id => { if (!visibleIds.has(id)) att.selected.delete(id); });
  $("#attMarkBody").innerHTML = rows.length ? rows.map(s => {
    const status = att.status.get(s.id) || "";
    return `<tr class="${att.dirty.has(s.id) ? "dirty" : ""}"><td class="check-col"><input type="checkbox" data-sel="${s.id}" ${att.selected.has(s.id) ? "checked" : ""}></td><td>${esc(s.roll_no)}</td><td>${esc(s.name)}</td><td>${esc(s.department)}</td><td>${esc(s.year_level)}</td><td><div class="seg"><button type="button" class="${status === "Present" ? "on-p" : ""}" data-action="att-set" data-id="${s.id}" data-status="Present">Present</button><button type="button" class="${status === "Absent" ? "on-a" : ""}" data-action="att-set" data-id="${s.id}" data-status="Absent">Absent</button></div>${status ? "" : '<span class="unsaved">not marked</span>'}</td></tr>`;
  }).join("") : '<tr><td colspan="6">No students match. Add students first or change the filters.</td></tr>';
  const all = $("#attSelectAll");
  all.checked = rows.length > 0 && rows.every(s => att.selected.has(s.id));
  all.indeterminate = !all.checked && rows.some(s => att.selected.has(s.id));
  $("#attSelectedCount").textContent = `${att.selected.size} selected`;
  const total = state.students.length;
  const p = state.students.filter(s => att.status.get(s.id) === "Present").length;
  const a = state.students.filter(s => att.status.get(s.id) === "Absent").length;
  $("#attSummary").innerHTML = `<span class="chip p">Present: ${p}</span><span class="chip a">Absent: ${a}</span><span class="chip u">Not marked: ${total - p - a}</span>` + (att.dirty.size ? `<span class="chip">Unsaved changes: ${att.dirty.size}</span>` : "");
  $("#saveAttendanceBtn").disabled = att.dirty.size === 0;
}
function setStatus(ids, status) {
  ids.forEach(id => { if (att.status.get(id) !== status) { att.status.set(id, status); att.dirty.add(id); } });
  renderAttendanceTable();
}
function markSelected(status) {
  if (!att.selected.size) { toast("Tick at least one student first."); return; }
  setStatus([...att.selected], status);
  att.selected.clear(); renderAttendanceTable();
}
$("#markPresentBtn").addEventListener("click", () => markSelected("Present"));
$("#markAbsentBtn").addEventListener("click", () => markSelected("Absent"));
$("#clearSelBtn").addEventListener("click", () => { att.selected.clear(); renderAttendanceTable(); });
$("#attSelectAll").addEventListener("change", event => {
  const rows = visibleAttStudents();
  rows.forEach(s => event.target.checked ? att.selected.add(s.id) : att.selected.delete(s.id));
  renderAttendanceTable();
});
$("#attMarkBody").addEventListener("change", event => {
  const box = event.target.closest("input[data-sel]");
  if (!box) return;
  const id = Number(box.dataset.sel);
  box.checked ? att.selected.add(id) : att.selected.delete(id);
  renderAttendanceTable();
});
["#attDept", "#attYear"].forEach(sel => $(sel).addEventListener("change", renderAttendanceTable));
$("#attSearch").addEventListener("input", renderAttendanceTable);
$("#attendanceDate").addEventListener("change", event => changeAttendanceDate(event.target.value));
async function changeAttendanceDate(date) {
  if (!date) { $("#attendanceDate").value = att.date; return; }
  if (att.dirty.size && !confirm("You have unsaved attendance changes. Discard them and switch date?")) { $("#attendanceDate").value = att.date; return; }
  $("#attendanceDate").value = date;
  await loadAttendanceDay(date);
}
$("#saveAttendanceBtn").addEventListener("click", async () => {
  if (!att.dirty.size) return;
  const button = $("#saveAttendanceBtn");
  button.disabled = true;
  try {
    const records = [...att.dirty].map(id => ({ student_id: id, status: att.status.get(id) }));
    const result = await send("POST", "/attendance/bulk", { attendance_date: att.date, records });
    toast(result.message);
    await loadAttendanceDay(att.date); loadAttendanceHistory(); loadDashboard();
  } catch (error) { toast(error.message); renderAttendanceTable(); }
});
async function loadAttendanceHistory() {
  try {
    const date = $("#historyDate").value;
    const rows = await api("/attendance" + (date ? "?date=" + encodeURIComponent(date) : ""));
    $("#attendanceBody").innerHTML = rows.length ? rows.map(r => `<tr><td>${esc(r.roll_no)}</td><td>${esc(r.name)}</td><td>${esc(r.attendance_date)}</td><td><span class="${r.status === "Present" ? "present" : "absent"}">${esc(r.status)}</span></td><td><div class="cell-actions"><button class="btn-edit" data-action="edit-attendance" data-date="${esc(r.attendance_date)}">Edit</button><button class="action-delete" data-action="delete-attendance" data-id="${r.id}" data-student="${r.student_id}" data-date="${esc(r.attendance_date)}">Delete</button></div></td></tr>`).join("") : '<tr><td colspan="5">No attendance records found.</td></tr>';
  } catch (error) { toast(error.message); }
}
$("#historyDate").addEventListener("change", loadAttendanceHistory);
$("#historyClear").addEventListener("click", () => { $("#historyDate").value = ""; loadAttendanceHistory(); });
async function deleteAttendance(btn) {
  if (!confirm("Delete this attendance record?")) return;
  try {
    await api("/attendance/" + btn.dataset.id, { method: "DELETE" });
    toast("Attendance record deleted.");
    if (btn.dataset.date === att.date) { const sid = Number(btn.dataset.student); att.status.delete(sid); att.dirty.delete(sid); renderAttendanceTable(); }
    loadAttendanceHistory(); loadDashboard();
  } catch (error) { toast(error.message); }
}

/* ---------------- one click handler for all action buttons ---------------- */
document.addEventListener("click", async event => {
  const button = event.target.closest("[data-action]");
  if (button) {
    const id = Number(button.dataset.id);
    switch (button.dataset.action) {
      case "edit-student": return editStudent(id);
      case "delete-student": return deleteStudent(id);
      case "edit-faculty": return editFaculty(id);
      case "delete-faculty": return deleteFaculty(id);
      case "edit-course": return editCourse(id);
      case "delete-course": return deleteCourse(id);
      case "att-set": return setStatus([id], button.dataset.status);
      case "edit-attendance":
        await changeAttendanceDate(button.dataset.date);
        $("#attendancePage").scrollIntoView({ behavior: "smooth" });
        return toast(`Editing attendance for ${button.dataset.date}. Change statuses and press Save.`);
      case "delete-attendance": return deleteAttendance(button);
    }
    return;
  }
  const row = event.target.closest("tr[data-course]");
  if (row) showCourseDetail(row.dataset.course);
});

initializeUI();
