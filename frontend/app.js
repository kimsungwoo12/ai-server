'use strict';

const API = '/api';

const state = {
  token: null,
  currentUser: null,
  companies: [],
  departments: [],
  selectedCompany: null,
  selectedDept: null,
  proposalRaw: '',
  pwModalUserId: null,
  tabsModalUserId: null,
  deptsModalUserId: null,
  allUsers: [],
  allDepartments: [],
  lastCatalogReq: null,
  currentSessionId: null,
  sessions: [],
  proposalTabs: [],
  activeProposalTabId: null,
  pendingOutline: null,
  regenSectionIdx: -1,
  regenSectionTitle: '',
  savedProposals: [],
  highlightDocId: null,
  attachedFile: null,   // 채팅 파일 첨부
  selectedModeId: null, // 현재 선택된 채팅 모드
  chatModes: [],        // 현재 부서의 채팅 모드 목록
};

// ── 초기화 ───────────────────────────────────────
document.addEventListener('DOMContentLoaded', initApp);

// 전역 단축키: Ctrl+K → 검색 열기, Escape → 검색 닫기
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
    e.preventDefault();
    if (state.token) openSearch();
  }
});

// ── 사용자 설정 자동 동기화 (탭 접근 권한·부서 변경 즉시 반영) ──
// apiFetch 대신 직접 fetch를 사용 — 토큰 만료 시 강제 로그아웃 없이 조용히 무시
let _lastUserSyncAt = 0;
async function _syncUserSettings() {
  if (!state.token || !state.currentUser) return;
  if (document.visibilityState !== 'visible') return;
  const now = Date.now();
  if (now - _lastUserSyncAt < 10000) return;  // 10초 이내 중복 방지
  _lastUserSyncAt = now;
  try {
    const res = await fetch(API + '/auth/me', {
      headers: { 'Authorization': `Bearer ${state.token}` }
    });
    if (!res.ok) return;  // 401 포함 오류 시 조용히 무시 (강제 로그아웃 없음)
    const fresh = await res.json();
    if (!fresh) return;
    const prev = state.currentUser;
    const tabsChanged  = fresh.allowed_tabs !== prev.allowed_tabs;
    const deptsChanged = JSON.stringify([...(fresh.department_ids||[])].sort()) !== JSON.stringify([...(prev.department_ids||[])].sort());
    if (tabsChanged || deptsChanged) {
      state.currentUser = fresh;
      applyRoleUI(fresh);
    }
  } catch { /* 네트워크 오류 무시 */ }
}

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') _syncUserSettings();
});
setInterval(_syncUserSettings, 120000);  // 2분 주기

async function initApp() {
  const token = localStorage.getItem('ai_token');
  if (token) {
    state.token = token;
    let user = null;
    try {
      user = await apiFetch('/auth/me');
    } catch {
      localStorage.removeItem('ai_token');
      state.token = null;
      showLoginScreen();
      return;
    }
    await afterLogin(user);
    return;
  }
  showLoginScreen();
}

function showLoginScreen() {
  document.getElementById('login-screen').style.display = 'flex';
  document.getElementById('app').style.display = 'none';
}

async function afterLogin(user) {
  state.currentUser = user;
  document.getElementById('login-screen').style.display = 'none';

  if (user.must_change_password) {
    // 강제 비밀번호 변경 — 앱은 아직 숨김
    document.getElementById('app').style.display = 'none';
    document.getElementById('forceNewPw').value = '';
    document.getElementById('forceNewPwConfirm').value = '';
    document.getElementById('forceChangePwError').style.display = 'none';
    document.getElementById('forceChangePwModal').style.display = 'flex';
    return;
  }

  document.getElementById('app').style.display = 'flex';
  applyRoleUI(user);
  await loadCompanies();
  loadProposalTabs();
  showTab('chat');
}

function forceChangePwKeydown(e) {
  if (e.key === 'Enter') submitForcePasswordChange();
}

async function submitForcePasswordChange() {
  const newPw = document.getElementById('forceNewPw').value;
  const confirm = document.getElementById('forceNewPwConfirm').value;
  const errEl = document.getElementById('forceChangePwError');
  errEl.style.display = 'none';

  if (!newPw || newPw.length < 6) {
    errEl.textContent = '비밀번호는 6자 이상이어야 합니다.';
    errEl.style.display = 'block';
    return;
  }
  if (newPw !== confirm) {
    errEl.textContent = '비밀번호가 일치하지 않습니다.';
    errEl.style.display = 'block';
    return;
  }

  try {
    await apiFetch(`/users/${state.currentUser.id}/password`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ new_password: newPw }),
    });
    document.getElementById('forceChangePwModal').style.display = 'none';
    state.currentUser.must_change_password = false;
    document.getElementById('app').style.display = 'flex';
    applyRoleUI(state.currentUser);
    await loadCompanies();
    loadProposalTabs();
    showTab('chat');
    showToast('비밀번호가 변경되었습니다. 환영합니다!', 'success');
  } catch (e) {
    errEl.textContent = e.message || '변경에 실패했습니다.';
    errEl.style.display = 'block';
  }
}

// ── 로그인 / 로그아웃 ────────────────────────────
function loginKeydown(e) {
  if (e.key === 'Enter') doLogin();
}

async function doLogin() {
  const username = document.getElementById('loginUsername').value.trim();
  const password = document.getElementById('loginPassword').value;
  const errEl = document.getElementById('login-error');
  const btn = document.getElementById('loginBtn');

  errEl.style.display = 'none';
  if (!username || !password) { errEl.textContent = '아이디와 비밀번호를 입력하세요.'; errEl.style.display = 'block'; return; }

  btn.disabled = true;
  btn.textContent = '로그인 중...';
  try {
    // apiFetch 대신 직접 fetch — 401을 강제 로그아웃 없이 처리
    const res = await fetch(API + '/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      errEl.textContent = err.detail || '로그인에 실패했습니다.';
      errEl.style.display = 'block';
      return;
    }
    const data = await res.json();
    state.token = data.access_token;
    localStorage.setItem('ai_token', data.access_token);
    await afterLogin(data.user);
  } catch (e) {
    errEl.textContent = '서버에 연결할 수 없습니다.';
    errEl.style.display = 'block';
  } finally {
    btn.disabled = false;
    btn.textContent = '로그인';
  }
}

function doLogout() {
  localStorage.removeItem('ai_token');
  state.token = null;
  state.currentUser = null;
  state.selectedDept = null;
  state.selectedCompany = null;
  document.getElementById('loginUsername').value = '';
  document.getElementById('loginPassword').value = '';
  showLoginScreen();
}

// ── 역할별 UI 적용 ───────────────────────────────
function applyRoleUI(user) {
  // 유저 정보 표시
  const name = user.display_name || user.username;
  document.getElementById('userDisplayName').textContent = name;
  document.getElementById('userAvatar').textContent = name.charAt(0).toUpperCase();
  const badge = document.getElementById('userRoleBadge');
  badge.textContent = { super_admin: '최고 관리자', dept_admin: '부서 관리자', user: '일반 사용자' }[user.role] || user.role;
  badge.className = `role-badge ${user.role}`;

  // 채팅 수정 노트 버튼: 최고관리자 / 부서관리자만 표시
  const chatNoteBtn = document.getElementById('chatNoteBtn');
  if (chatNoteBtn) {
    chatNoteBtn.style.display = ['super_admin', 'dept_admin'].includes(user.role) ? 'flex' : 'none';
  }
  // 채팅 모드 관리 버튼: 관리자만 표시
  const modeManageBtn = document.getElementById('modeManageBtn');
  if (modeManageBtn) {
    modeManageBtn.style.display = ['super_admin', 'dept_admin'].includes(user.role) ? 'inline-flex' : 'none';
  }

  if (user.role === 'super_admin') {
    document.getElementById('selectorSection').style.display = 'block';
    document.getElementById('fixedDeptInfo').style.display = 'none';
    document.getElementById('btn-admin').style.display = 'flex';
    document.getElementById('chatWelcomeSub').textContent = '부서를 선택한 후 질문해 주세요.';
  } else {
    // dept_admin / user: 부서 고정
    document.getElementById('selectorSection').style.display = 'none';
    document.getElementById('fixedDeptInfo').style.display = 'block';
    document.getElementById('btn-admin').style.display = user.role === 'dept_admin' ? 'flex' : 'none';
    document.getElementById('chatWelcomeSub').textContent = '질문을 입력하세요.';
    // 제안서 업로드 영역: 일반 user도 접근 가능하지만 업로드는 dept_admin+
    document.getElementById('uploadArea').style.display = user.role === 'user' ? 'none' : 'block';
    document.getElementById('docTypeSelect').closest('.doc-type-row').style.display = user.role === 'user' ? 'none' : 'flex';

    // 탭 가시성 제어 — allowed_tabs 여부와 무관하게 항상 명시적으로 적용
    const _allTabs = ['chat', 'docs', 'proposal', 'catalog', 'quote', 'hotel', 'seminar', 'layout'];
    if (user.allowed_tabs) {
      const allowed = user.allowed_tabs.split(',').map(t => t.trim()).filter(Boolean);
      _allTabs.forEach(tab => {
        const btn = document.getElementById(`btn-${tab}`);
        if (btn) btn.style.display = allowed.includes(tab) ? 'flex' : 'none';
      });
      // 현재 활성 탭이 더 이상 허용되지 않는 경우에만 첫 번째 허용 탭으로 이동
      const activeSection = document.querySelector('.tab-content.active');
      const activeTab = activeSection ? activeSection.id.replace('tab-', '') : null;
      if (allowed.length > 0 && (!activeTab || !allowed.includes(activeTab))) {
        showTab(allowed[0]);
      }
    } else {
      // allowed_tabs 없음 = 전체 탭 허용 (이전에 숨겨진 탭도 다시 표시)
      _allTabs.forEach(tab => {
        const btn = document.getElementById(`btn-${tab}`);
        if (btn) btn.style.display = 'flex';
      });
    }
  }

  // super_admin 전용 사용자 생성 폼 요소
  const superAdminOption = document.getElementById('superAdminOption');
  if (superAdminOption) superAdminOption.style.display = user.role === 'super_admin' ? '' : 'none';
  const orgSection = document.getElementById('orgManageSection');
  if (orgSection) orgSection.style.display = user.role === 'super_admin' ? 'block' : 'none';
}

// ── 관계사 / 부서 ─────────────────────────────────
async function loadCompanies() {
  try {
    state.companies = await apiFetch('/companies/');
    const sel = document.getElementById('companySelect');
    if (sel) {
      sel.innerHTML = '<option value="">-- 선택 --</option>';
      state.companies.forEach(c => { sel.innerHTML += `<option value="${c.id}">${escHtml(c.name)}</option>`; });
    }
    // dept_admin / user: 자신의 부서 자동 선택
    if (state.currentUser.role !== 'super_admin') {
      const depts = await apiFetch('/departments/');
      state.departments = depts;
      state.allDepartments = depts;
      if (depts.length > 0) {
        const dept = depts[0];
        state.selectedDept = dept;
        const co = state.companies.find(c => c.id === dept.company_id);
        state.selectedCompany = co || null;
        document.getElementById('fixedDeptName').textContent =
          (co ? co.name + ' > ' : '') + dept.name;
        refreshDeptDependentTabs();
        loadSessions();
        loadChatModes();
      }
    } else {
      // super_admin: 마지막으로 선택했던 관계사·부서 복원
      const savedCompanyId = localStorage.getItem('ai_selected_company_id');
      const savedDeptId = parseInt(localStorage.getItem('ai_selected_dept_id') || '0');
      if (savedCompanyId && sel) {
        sel.value = savedCompanyId;
        const co = state.companies.find(c => String(c.id) === savedCompanyId);
        if (co) {
          state.selectedCompany = co;
          try {
            state.departments = await apiFetch(`/departments/?company_id=${savedCompanyId}`);
            renderDeptList();
            if (savedDeptId) {
              const dept = state.departments.find(d => d.id === savedDeptId);
              if (dept) {
                state.selectedDept = dept;
                renderDeptList();
                updateSelection();
                refreshDeptDependentTabs();
                loadSessions();
                loadChatModes();
              }
            }
          } catch { /* silent */ }
        }
      }
    }
  } catch (e) {
    showToast('데이터 로드 실패: ' + e.message, 'error');
  }
}

async function onCompanyChange() {
  const companyId = parseInt(document.getElementById('companySelect').value);
  state.selectedCompany = state.companies.find(c => c.id === companyId) || null;
  state.selectedDept = null;
  localStorage.setItem('ai_selected_company_id', String(companyId || ''));
  localStorage.removeItem('ai_selected_dept_id');
  updateSelection();
  if (!companyId) { document.getElementById('deptList').innerHTML = ''; return; }
  try {
    state.departments = await apiFetch(`/departments/?company_id=${companyId}`);
    renderDeptList();
  } catch (e) { showToast('부서 로드 실패: ' + e.message, 'error'); }
}

function renderDeptList() {
  const el = document.getElementById('deptList');
  if (!state.departments.length) {
    el.innerHTML = '<div style="font-size:12px;color:#64748b;padding:6px 2px">등록된 부서 없음</div>';
    return;
  }
  el.innerHTML = state.departments.map(d =>
    `<div class="dept-item ${state.selectedDept?.id === d.id ? 'active' : ''}" onclick="selectDept(${d.id})">${escHtml(d.name)}</div>`
  ).join('');
}

function selectDept(deptId) {
  state.selectedDept = state.departments.find(d => d.id === deptId) || null;
  state.currentSessionId = null;
  state.selectedModeId = null;
  localStorage.setItem('ai_selected_dept_id', String(deptId));
  renderDeptList();
  updateSelection();
  refreshDeptDependentTabs();
  loadSessions();
  loadChatModes();
  newChat();
}

function refreshDeptDependentTabs() {
  if (state.activeTab === 'docs') refreshDocs();
  if (state.activeTab === 'proposal') refreshProposalDeptCheck();
}

function updateSelection() {
  const el = document.getElementById('currentSelection');
  const txt = document.getElementById('selectionText');
  if (el && state.selectedCompany && state.selectedDept) {
    txt.textContent = `${state.selectedCompany.name} > ${state.selectedDept.name}`;
    el.style.display = 'block';
  } else if (el) {
    el.style.display = 'none';
  }
  // 모바일 헤더 부서명 업데이트
  const badge = document.getElementById('mobileDeptBadge');
  if (badge) badge.textContent = state.selectedDept ? state.selectedDept.name : '';
}

// ── 모바일 사이드바 / 세션 패널 ──────────────────
function toggleSidebar() {
  const sidebar = document.getElementById('mainSidebar');
  const overlay = document.getElementById('sidebarOverlay');
  sidebar.classList.toggle('open');
  overlay.classList.toggle('show');
}

function closeSidebar() {
  const sidebar = document.getElementById('mainSidebar');
  const overlay = document.getElementById('sidebarOverlay');
  sidebar.classList.remove('open');
  overlay.classList.remove('show');
}

function toggleSessionsPanel() {
  const panel = document.getElementById('sessionsPanel');
  panel.classList.toggle('mobile-open');
}

function isMobile() {
  return window.innerWidth <= 768;
}

// ── 탭 전환 ──────────────────────────────────────
let activeTab = 'chat';
function showTab(tab) {
  activeTab = tab;
  document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(el => el.classList.remove('active'));
  document.getElementById(`tab-${tab}`).classList.add('active');
  document.getElementById(`btn-${tab}`).classList.add('active');
  if (tab === 'chat') {
    // 저장된 모드로 버튼 상태 동기화 (페이지 로드 직후에도 올바른 UI 표시)
    document.getElementById('btnModeDesk')?.classList.toggle('active', chatServiceMode === 'desk');
    document.getElementById('btnModeLLM')?.classList.toggle('active', chatServiceMode === 'llm');
    const chatTitle = document.getElementById('chatTabTitle');
    if (chatTitle) chatTitle.textContent = chatServiceMode === 'llm' ? 'LLM 서비스' : 'AI 채팅';
  }
  if (tab === 'docs') refreshDocs();
  if (tab === 'admin') refreshAdmin();
  if (tab === 'proposal') { refreshProposalDeptCheck(); loadSavedProposals(); }
  if (tab === 'catalog') initCatalogTab();
  if (tab === 'quote') initQuoteTab();
  if (tab === 'hotel') initHotelQuoteTab();
  if (tab === 'seminar') loadSeminarSaves();
  if (tab === 'layout') initLayoutTab();
  // 모바일: 탭 선택 시 사이드바 닫기
  if (isMobile()) closeSidebar();
}

// ── 채팅 서비스 모드 전환 ────────────────────────────────────
// 'desk' = 사내 AI 어시스턴트 (RAG + 선택적 웹검색)
// 'llm'  = LLM 서비스 (ChatGPT처럼 자유 대화 + 항상 웹검색)
let chatServiceMode = localStorage.getItem('chat_service_mode') || 'desk';

function setChatServiceMode(mode) {
  chatServiceMode = mode;
  localStorage.setItem('chat_service_mode', mode);
  document.getElementById('btnModeDesk').classList.toggle('active', mode === 'desk');
  document.getElementById('btnModeLLM').classList.toggle('active', mode === 'llm');
  // 탭 제목 변경
  const title = document.getElementById('chatTabTitle');
  if (title) title.textContent = mode === 'llm' ? 'LLM 서비스' : 'AI 채팅';
  // 세션 목록 현재 모드로 즉시 필터링
  renderSessionList();
  // 새 대화 시작 (모드 전환 시 컨텍스트 초기화)
  newChat();
  // 웰컴 메시지 변경
  const msgs = document.getElementById('chatMessages');
  if (msgs) {
    msgs.innerHTML = mode === 'llm'
      ? `<div class="welcome-msg"><p>🤖 LLM 서비스</p><p style="font-size:13px;color:#94a3b8">ChatGPT처럼 자유롭게 대화하세요.<br>항상 실시간 웹검색을 반영합니다.</p></div>`
      : `<div class="welcome-msg"><p>👋 안녕하세요!</p><p id="chatWelcomeSub">${state.selectedDept ? '질문을 입력하세요.' : '부서를 선택한 후 질문해 주세요.'}</p></div>`;
  }
}

// ── 채팅 ─────────────────────────────────────────
function onChatKeydown(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(); }
}

async function sendMessage() {
  if (!state.selectedDept) { showToast('부서를 먼저 선택해 주세요.', 'info'); return; }
  const input = document.getElementById('chatInput');
  const question = input.value.trim();
  const hasFile = !!state.attachedFile;
  if (!question && !hasFile) return;
  input.value = '';
  if (isMobile()) document.getElementById('sessionsPanel')?.classList.remove('mobile-open');

  const msgs = document.getElementById('chatMessages');
  const welcome = msgs.querySelector('.welcome-msg');
  if (welcome) welcome.remove();

  const displayQ = hasFile
    ? (question || `[파일 요약] ${state.attachedFile.name}`)
    : question;
  const fileTag = hasFile ? `<div style="font-size:12px;color:#64748b;margin-top:4px">📎 ${escHtml(state.attachedFile.name)}</div>` : '';
  msgs.innerHTML += `<div class="msg user"><div class="msg-avatar">&#x1F464;</div><div class="msg-bubble">${escHtml(displayQ)}${fileTag}</div></div>`;
  msgs.scrollTop = msgs.scrollHeight;

  const typingEl = document.createElement('div');
  typingEl.className = 'msg assistant';
  typingEl.innerHTML = `<div class="msg-avatar">&#x1F916;</div><div class="msg-bubble"><div class="typing-indicator"><span></span><span></span><span></span></div></div>`;
  msgs.appendChild(typingEl);
  msgs.scrollTop = msgs.scrollHeight;

  const fileToSend = state.attachedFile;
  if (hasFile) removeAttachedFile();

  const wasNewSession = !state.currentSessionId;
  try {
    if (fileToSend) {
      // 파일 분석 경로 (스트리밍 미지원, 기존 방식 유지)
      const form = new FormData();
      form.append('department_id', state.selectedDept.id);
      form.append('question', question);
      if (state.currentSessionId) form.append('session_id', state.currentSessionId);
      form.append('file', fileToSend);
      const data = await apiFetch('/chat/analyze-file', { method: 'POST', body: form });
      typingEl.remove();
      if (data.session_id) state.currentSessionId = data.session_id;
      const sourcesHtml = buildSourcesHtml(data.sources);
      msgs.innerHTML += `<div class="msg assistant"><div class="msg-avatar">&#x1F916;</div><div><div class="msg-bubble">${renderMarkdown(data.answer)}</div>${sourcesHtml}</div></div>`;
      if (wasNewSession) await loadSessions();
      else renderSessionList();
    } else {
      // 일반 채팅 — 스트리밍 경로
      const isLLM = chatServiceMode === 'llm';
      const res = await fetch(API + '/chat/stream', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${state.token}`,
        },
        body: JSON.stringify({
          department_id: state.selectedDept.id,
          question,
          use_websearch: true,
          session_id: state.currentSessionId || null,
          mode_id: isLLM ? null : (state.selectedModeId || null),
          llm_mode: isLLM,
        }),
      });

      if (res.status === 401) {
        localStorage.removeItem('ai_token');
        state.token = null;
        showLoginScreen();
        throw new Error('세션이 만료되었습니다. 다시 로그인해 주세요.');
      }
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        throw new Error(err.detail || '요청 실패');
      }

      // 타이핑 인디케이터 제거 후 스트리밍 버블 생성
      typingEl.remove();
      const assistantEl = document.createElement('div');
      assistantEl.className = 'msg assistant';
      assistantEl.innerHTML = `<div class="msg-avatar">&#x1F916;</div><div><div class="msg-bubble"></div></div>`;
      msgs.appendChild(assistantEl);
      const bubble = assistantEl.querySelector('.msg-bubble');
      const contentWrapper = assistantEl.children[1];

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let fullAnswer = '';
      let finalData = null;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop(); // 미완성 줄은 다음 청크에서 처리
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue;
          let event;
          try { event = JSON.parse(line.slice(6)); } catch { continue; }
          if (event.type === 'delta') {
            fullAnswer += event.text;
            bubble.innerHTML = escHtml(fullAnswer).replace(/\n/g, '<br>');
            msgs.scrollTop = msgs.scrollHeight;
          } else if (event.type === 'done') {
            finalData = event;
          } else if (event.type === 'error') {
            throw new Error(event.message);
          }
        }
      }

      // 스트리밍 완료 후 마크다운 렌더링 및 출처 표시
      bubble.innerHTML = renderMarkdown(fullAnswer);
      if (finalData) {
        if (finalData.session_id) state.currentSessionId = finalData.session_id;
        const sourcesHtml = buildSourcesHtml(finalData.sources || []);
        if (sourcesHtml) contentWrapper.innerHTML += sourcesHtml;
      }
      if (wasNewSession) await loadSessions();
      else renderSessionList();
    }
  } catch (e) {
    typingEl.remove();
    msgs.innerHTML += `<div class="msg assistant"><div class="msg-avatar">&#x1F916;</div><div class="msg-bubble" style="color:#ef4444">오류: ${escHtml(e.message)}</div></div>`;
  }
  msgs.scrollTop = msgs.scrollHeight;
}

// ── 채팅 파일 첨부 ─────────────────────────────────
function onChatFileSelect(e) {
  const file = e.target.files[0];
  e.target.value = '';
  if (!file) return;
  state.attachedFile = file;
  document.getElementById('attachedFileName').textContent = file.name;
  document.getElementById('attachedFileBar').classList.add('visible');
  document.getElementById('chatInput').focus();
}

function removeAttachedFile() {
  state.attachedFile = null;
  document.getElementById('attachedFileBar').classList.remove('visible');
  document.getElementById('attachedFileName').textContent = '';
}

// ── 채팅 세션 ─────────────────────────────────────
async function loadSessions() {
  if (!state.selectedDept) { renderSessionList(); return; }
  try {
    state.sessions = await apiFetch(`/chat/sessions?department_id=${state.selectedDept.id}`);
    renderSessionList();
  } catch { state.sessions = []; renderSessionList(); }
}

function renderSessionList() {
  const el = document.getElementById('sessionList');
  if (!el) return;

  // 현재 모드에 맞는 세션만 필터링
  const filtered = state.sessions.filter(s => (s.service_mode || 'desk') === chatServiceMode);

  if (!filtered.length) {
    el.innerHTML = '<div style="font-size:12px;color:#94a3b8;padding:6px 4px">대화 내역 없음</div>';
    return;
  }
  el.innerHTML = filtered.map(s => `
    <div class="session-item ${state.currentSessionId === s.id ? 'active' : ''}" onclick="selectSession(${s.id})">
      <span class="session-item-title" ondblclick="event.stopPropagation();startRenameSession(${s.id},this)">${escHtml(s.title)}</span>
      <div class="session-item-actions">
        <button class="session-rename-btn" onclick="event.stopPropagation();startRenameSession(${s.id},this.closest('.session-item').querySelector('.session-item-title'))" title="제목 수정">&#x270F;</button>
        <button class="session-del-btn" onclick="event.stopPropagation();deleteSession(${s.id})" title="삭제">&#x2715;</button>
      </div>
    </div>`).join('');
}

function newChat() {
  state.currentSessionId = null;
  const msgs = document.getElementById('chatMessages');
  if (msgs) {
    msgs.innerHTML = `<div class="welcome-msg"><p>&#x1F44B; 안녕하세요!</p><p id="chatWelcomeSub">${state.selectedDept ? '질문을 입력하세요.' : '부서를 선택한 후 질문해 주세요.'}</p></div>`;
  }
  renderSessionList();
}

async function selectSession(sessionId) {
  state.currentSessionId = sessionId;
  renderSessionList();
  if (isMobile()) document.getElementById('sessionsPanel')?.classList.remove('mobile-open');
  const msgs = document.getElementById('chatMessages');
  msgs.innerHTML = '<div style="text-align:center;color:#94a3b8;font-size:13px;padding:20px">불러오는 중...</div>';
  try {
    const messages = await apiFetch(`/chat/sessions/${sessionId}/messages`);
    msgs.innerHTML = '';
    if (!messages.length) {
      msgs.innerHTML = '<div class="welcome-msg"><p>대화 내역이 없습니다.</p></div>';
      return;
    }
    messages.forEach(m => {
      msgs.innerHTML += `<div class="msg user"><div class="msg-avatar">&#x1F464;</div><div class="msg-bubble">${escHtml(m.question)}</div></div>`;
      msgs.innerHTML += `<div class="msg assistant"><div class="msg-avatar">&#x1F916;</div><div class="msg-bubble">${renderMarkdown(m.answer)}</div></div>`;
    });
    msgs.scrollTop = msgs.scrollHeight;
  } catch (e) { msgs.innerHTML = `<div class="welcome-msg"><p style="color:#ef4444">로드 실패: ${escHtml(e.message)}</p></div>`; }
}

async function deleteSession(sessionId) {
  if (!confirm('이 대화를 삭제하시겠습니까?')) return;
  try {
    await apiFetch(`/chat/sessions/${sessionId}`, { method: 'DELETE' });
    if (state.currentSessionId === sessionId) newChat();
    await loadSessions();
  } catch (e) { showToast('삭제 실패: ' + e.message, 'error'); }
}

function startRenameSession(sessionId, titleEl) {
  const current = titleEl.textContent;
  const sessionItem = titleEl.closest('.session-item');
  const actionsEl = sessionItem?.querySelector('.session-item-actions');
  if (actionsEl) actionsEl.style.display = 'none';

  const input = document.createElement('input');
  input.type = 'text';
  input.value = current;
  input.className = 'session-rename-input';
  input.onclick = e => e.stopPropagation();

  const save = async () => {
    const newTitle = input.value.trim();
    if (newTitle && newTitle !== current) {
      try {
        await apiFetch(`/chat/sessions/${sessionId}`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title: newTitle }),
        });
        const s = state.sessions.find(x => x.id === sessionId);
        if (s) s.title = newTitle;
      } catch (e) { showToast('제목 수정 실패: ' + e.message, 'error'); }
    }
    renderSessionList();
  };

  input.addEventListener('blur', save);
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); input.blur(); }
    if (e.key === 'Escape') { renderSessionList(); }
  });

  titleEl.replaceWith(input);
  input.focus();
  input.select();
}

function buildSourcesHtml(sources) {
  if (!sources?.length) return '';
  const badges = sources.slice(0, 8).map(s => {
    if (s.type === 'file') {
      return `<span class="source-badge internal">&#x1F4CE; ${escHtml(s.filename)}</span>`;
    }
    if (s.type === 'internal') {
      const label = escHtml(s.filename || '내부 문서');
      // doc_id가 있고 노트(1,000,000+)가 아닌 경우만 미리보기 가능
      const canPreview = s.doc_id && s.doc_id < 1_000_000 && s.doc_type !== 'note';
      if (canPreview) {
        return `<button class="source-badge internal source-badge-btn" onclick="previewDocument(${s.doc_id},${!!s.is_shared})" title="클릭하여 원본 파일 열기">&#x1F4C4; ${label} <span class="source-badge-open">&#x1F517; 원본 열기</span></button>`;
      }
      const icon = s.doc_type === 'note' ? '&#x1F4DD;' : '&#x1F4C4;';
      return `<span class="source-badge internal">${icon} ${label}</span>`;
    }
    // web
    const title = escHtml(s.title || '웹 자료');
    if (s.url) {
      return `<a class="source-badge web source-badge-link" href="${escHtml(s.url)}" target="_blank" rel="noopener noreferrer" title="${escHtml(s.url)}">&#x1F310; ${title} <span class="source-badge-open">&#x2197;</span></a>`;
    }
    return `<span class="source-badge web">&#x1F310; ${title}</span>`;
  }).join('');
  return `<div class="msg-sources"><span style="font-size:11px;color:#94a3b8;margin-right:4px">참조:</span>${badges}</div>`;
}

// ── 문서 관리 ─────────────────────────────────────
function refreshDocs() {
  const noDept = document.getElementById('docsNoDept');
  const content = document.getElementById('docsContent');
  const mobileNotice = document.getElementById('mobilePcOnly');

  // 모바일에서는 PC 전용 안내만 표시
  if (isMobile()) {
    if (mobileNotice) mobileNotice.style.display = 'flex';
    noDept.style.display = 'none';
    content.style.display = 'none';
    return;
  }

  if (mobileNotice) mobileNotice.style.display = 'none';
  if (!state.selectedDept) { noDept.style.display = 'flex'; content.style.display = 'none'; return; }
  noDept.style.display = 'none';
  content.style.display = 'flex';
  loadDocuments();
}

async function loadDocuments() {
  if (!state.selectedDept) return;
  try {
    const docs = await apiFetch(`/documents/?department_id=${state.selectedDept.id}`);
    renderDocList(docs);
  } catch (e) { showToast('문서 로드 실패: ' + e.message, 'error'); }
  const isAdmin = state.currentUser?.role !== 'user';
  const notesSection = document.getElementById('notesSection');
  if (notesSection) notesSection.style.display = isAdmin ? 'block' : 'none';
  if (isAdmin) loadNotes();
  refreshSharedDocs();
}

function renderDocList(docs) {
  const el = document.getElementById('docList');
  const statusEl = document.getElementById('templateStatus');

  // 제안서 양식 상태 표시
  const tplDoc = docs.find(d => d.doc_type === 'template');
  if (statusEl) {
    if (tplDoc) {
      statusEl.style.display = 'flex';
      statusEl.innerHTML = `<span class="tpl-active-icon">&#x2705;</span> 제안서 양식: <strong>${escHtml(tplDoc.original_filename)}</strong> — 이 양식으로 PPTX가 생성됩니다.`;
    } else {
      statusEl.style.display = 'none';
    }
  }

  // 배치 바 초기화
  const batchBar = document.getElementById('batchBar');
  const isAdmin = state.currentUser?.role !== 'user';
  if (batchBar) batchBar.classList.toggle('visible', isAdmin && docs.length > 0);
  updateBatchBar();

  if (!docs.length) { el.innerHTML = '<div style="color:#94a3b8;font-size:14px;padding:10px 0">등록된 문서가 없습니다.</div>'; return; }
  const icons = { pdf: '&#x1F4D5;', docx: '&#x1F4C4;', doc: '&#x1F4C4;', xlsx: '&#x1F4CA;', xls: '&#x1F4CA;', txt: '&#x1F4C3;', md: '&#x1F4C3;', csv: '&#x1F4CA;', pptx: '&#x1F4CA;', ppt: '&#x1F4CA;' };
  el.innerHTML = docs.map(d => `
    <div class="doc-item${d.doc_type === 'template' ? ' doc-item-template' : ''}" data-doc-id="${d.id}">
      ${isAdmin ? `<input type="checkbox" class="doc-check" data-id="${d.id}" onchange="onDocCheck()" />` : ''}
      <div class="doc-icon">${icons[d.file_type] || '&#x1F4C4;'}</div>
      <div class="doc-info">
        <div class="doc-name">${escHtml(d.original_filename)}${d.doc_type === 'template' ? ' <span class="tpl-badge">양식</span>' : ''}</div>
        <div class="doc-meta"><span class="doc-badge ${d.doc_type}">${docTypeLabel(d.doc_type)}</span> &nbsp;청크 ${d.chunk_count}개 &nbsp;&#xB7;&nbsp; ${formatDate(d.created_at)}</div>
      </div>
      <button class="reprocess-btn" onclick="previewDocument(${d.id})" title="원본 파일 열기 (새 탭)" style="font-size:16px">&#x1F517;</button>
      <button class="reprocess-btn" onclick="previewExtractedText(${d.id})" title="추출 텍스트 확인 (AI 학습 내용)" style="font-size:16px">&#x1F441;</button>${isAdmin ? `<button class="reprocess-btn" onclick="reprocessDocument(${d.id})" title="텍스트 재추출 (이미지 기반 PDF 등)">&#x1F504;</button><button class="delete-btn" onclick="deleteDocument(${d.id})" title="삭제">&#x1F5D1;</button>` : ''}
    </div>`).join('');

  // 검색 결과에서 이동한 경우: 해당 문서로 스크롤 + 하이라이트
  if (state.highlightDocId) {
    const targetId = state.highlightDocId;
    state.highlightDocId = null;
    setTimeout(() => {
      const target = document.querySelector(`.doc-item[data-doc-id="${targetId}"]`);
      if (target) {
        target.scrollIntoView({ behavior: 'smooth', block: 'center' });
        target.classList.add('doc-highlight-flash');
        setTimeout(() => target.classList.remove('doc-highlight-flash'), 1800);
      }
    }, 120);
  }
}

function docTypeLabel(t) { return { manual: '메뉴얼', proposal: '제안서', template: '제안서 양식', other: '기타' }[t] || t; }

// ── 공통 문서 ─────────────────────────────────────
function refreshSharedDocs() {
  const isSuperAdmin = state.currentUser?.role === 'super_admin';
  const isAdmin = state.currentUser?.role !== 'user';
  const section = document.getElementById('sharedDocsSection');
  if (!section || !state.selectedDept) { if (section) section.style.display = 'none'; return; }

  section.style.display = 'block';

  // 회사 공통 레이블 업데이트
  const company = state.companies.find(c => c.id === state.selectedDept.company_id);
  const coLabel = document.getElementById('sharedCoLabel');
  if (coLabel) coLabel.textContent = `${company?.name || '회사'} 공통 문서`;

  // 업로드 영역 (관리자만)
  const uploadCo = document.getElementById('sharedUploadCo');
  if (uploadCo) uploadCo.style.display = isAdmin ? 'flex' : 'none';

  // 전 관계사 공통 섹션 (super_admin만)
  const globalSection = document.getElementById('globalDocsSection');
  if (globalSection) globalSection.style.display = isSuperAdmin ? 'block' : 'none';

  loadSharedDocs('co', state.selectedDept.company_id);
  if (isSuperAdmin) loadSharedDocs('global', null);
}

async function loadSharedDocs(scope, companyId) {
  const listId = scope === 'global' ? 'sharedDocListGlobal' : 'sharedDocListCo';
  const el = document.getElementById(listId);
  if (!el) return;
  try {
    const param = companyId !== null && companyId !== undefined ? `?company_id=${companyId}` : '';
    const docs = await apiFetch(`/documents/shared${param}`);
    renderSharedDocList(el, docs, companyId);
  } catch (e) { el.innerHTML = `<div style="color:#ef4444;font-size:13px;padding:8px 0">로드 실패: ${e.message}</div>`; }
}

function renderSharedDocList(el, docs, companyId) {
  const isAdmin = state.currentUser?.role !== 'user';
  const icons = { pdf: '&#x1F4D5;', docx: '&#x1F4C4;', doc: '&#x1F4C4;', xlsx: '&#x1F4CA;', xls: '&#x1F4CA;', txt: '&#x1F4C3;', md: '&#x1F4C3;', csv: '&#x1F4CA;', pptx: '&#x1F4CA;', ppt: '&#x1F4CA;' };
  if (!docs.length) { el.innerHTML = '<div style="color:#94a3b8;font-size:13px;padding:8px 0">등록된 공통 문서가 없습니다.</div>'; return; }
  el.innerHTML = docs.map(d => `
    <div class="doc-item" data-shared-id="${d.id}">
      <div class="doc-icon">${icons[d.file_type] || '&#x1F4C4;'}</div>
      <div class="doc-info">
        <div class="doc-name">${escHtml(d.original_filename)}</div>
        <div class="doc-meta"><span class="doc-badge ${d.doc_type}">${docTypeLabel(d.doc_type)}</span> &nbsp;청크 ${d.chunk_count}개 &nbsp;&#xB7;&nbsp; ${formatDate(d.created_at)}</div>
      </div>
      <button class="reprocess-btn" onclick="previewSharedDocFile(${d.id})" title="원본 파일 열기 (새 탭)" style="font-size:16px">&#x1F517;</button>
      <button class="reprocess-btn" onclick="previewSharedDoc(${d.id})" title="텍스트 미리보기" style="font-size:16px">&#x1F441;</button>
      ${isAdmin ? `<button class="reprocess-btn" onclick="reprocessSharedDoc(${d.id}, ${d.company_id !== null && d.company_id !== undefined ? d.company_id : 'null'})" title="재처리">&#x1F504;</button><button class="delete-btn" onclick="deleteSharedDoc(${d.id}, ${d.company_id !== null && d.company_id !== undefined ? d.company_id : 'null'})" title="삭제">&#x1F5D1;</button>` : ''}
    </div>`).join('');
}

async function handleSharedUpload(e, scope) {
  const file = e.target.files[0];
  e.target.value = '';
  if (!file) return;
  if (!state.selectedDept) { showToast('부서를 먼저 선택해 주세요.', 'info'); return; }

  const companyId = scope === 'global' ? null : state.selectedDept.company_id;
  const docType = document.getElementById(scope === 'global' ? 'sharedDocTypeGlobal' : 'sharedDocTypeCo').value;

  showToast(`업로드 중: ${file.name}`, 'info');
  try {
    const form = new FormData();
    if (companyId !== null) form.append('company_id', companyId);
    form.append('doc_type', docType);
    form.append('file', file);
    await apiFetch('/documents/shared/upload', { method: 'POST', body: form });
    showToast(`${file.name} 업로드 완료`, 'success');
    loadSharedDocs(scope, companyId);
  } catch (e) { showToast('업로드 실패: ' + e.message, 'error'); }
}

async function reprocessSharedDoc(docId, companyId) {
  if (!confirm('재처리하시겠습니까?')) return;
  showToast('재처리 중...', 'info');
  try {
    const doc = await apiFetch(`/documents/shared/${docId}/reprocess`, { method: 'POST' });
    showToast(`재처리 완료: 청크 ${doc.chunk_count}개`, 'success');
    loadSharedDocs(companyId === null ? 'global' : 'co', companyId);
  } catch (e) { showToast('재처리 실패: ' + e.message, 'error'); }
}

async function deleteSharedDoc(docId, companyId) {
  if (!confirm('이 공통 문서를 삭제하시겠습니까?')) return;
  try {
    await apiFetch(`/documents/shared/${docId}`, { method: 'DELETE' });
    showToast('삭제되었습니다.', 'success');
    loadSharedDocs(companyId === null ? 'global' : 'co', companyId);
  } catch (e) { showToast('삭제 실패: ' + e.message, 'error'); }
}

function previewSharedDocFile(docId) {
  const url = `${API}/documents/shared/${docId}/file?token=${encodeURIComponent(state.token)}`;
  window.open(url, '_blank');
}

async function previewSharedDoc(docId) {
  const modal = document.getElementById('docPreviewModal');
  const titleEl = document.getElementById('docPreviewTitle');
  const metaEl = document.getElementById('docPreviewMeta');
  const contentEl = document.getElementById('docPreviewContent');
  titleEl.textContent = '불러오는 중...';
  metaEl.textContent = '';
  contentEl.textContent = '';
  modal.style.display = 'flex';
  try {
    const data = await apiFetch(`/documents/shared/${docId}/content`);
    titleEl.textContent = data.filename || '공통 문서 미리보기';
    metaEl.textContent = `청크 ${data.chunk_count}개 · 공통 문서`;
    contentEl.textContent = data.content;
  } catch (e) {
    titleEl.textContent = '오류';
    contentEl.textContent = '불러오기 실패: ' + e.message;
  }
}

// ── 체크박스 / 배치 재색인 ─────────────────────────
function getCheckedDocIds() {
  return [...document.querySelectorAll('#docList .doc-check:checked')].map(el => parseInt(el.dataset.id));
}

function onDocCheck() {
  updateBatchBar();
  // 전체선택 체크박스 상태 동기화
  const all = document.querySelectorAll('#docList .doc-check');
  const checked = document.querySelectorAll('#docList .doc-check:checked');
  const allChk = document.getElementById('checkAll');
  if (allChk) allChk.checked = all.length > 0 && checked.length === all.length;
  // 체크된 항목 배경 강조
  document.querySelectorAll('#docList .doc-item').forEach(item => {
    const chk = item.querySelector('.doc-check');
    item.classList.toggle('checked', chk?.checked ?? false);
  });
}

function toggleAllDocs(checked) {
  document.querySelectorAll('#docList .doc-check').forEach(el => { el.checked = checked; });
  onDocCheck();
}

function updateBatchBar() {
  const count = getCheckedDocIds().length;
  const countEl = document.getElementById('batchCount');
  if (countEl) countEl.textContent = `${count}개 선택됨`;
}

async function batchReprocess() {
  const ids = getCheckedDocIds();
  if (!ids.length) { showToast('재색인할 문서를 선택해 주세요.', 'info'); return; }
  if (!confirm(`선택한 ${ids.length}개 문서를 재색인합니다. 계속하시겠습니까?`)) return;

  const btn = document.getElementById('batchReindexBtn');
  btn.disabled = true;
  btn.textContent = `0 / ${ids.length} 처리 중...`;

  let success = 0, failed = 0;
  for (const docId of ids) {
    try {
      await apiFetch(`/documents/${docId}/reprocess`, { method: 'POST' });
      success++;
    } catch {
      failed++;
    }
    btn.textContent = `${success + failed} / ${ids.length} 처리 중...`;
  }

  btn.disabled = false;
  btn.textContent = '선택 재색인';
  toggleAllDocs(false);
  showToast(`재색인 완료 — 성공 ${success}개${failed ? ` / 실패 ${failed}개` : ''}`, failed ? 'error' : 'success');
  loadDocuments();
}

function onFileSelect(e) { const f = e.target.files[0]; if (f) handleUpload(f); e.target.value = ''; }
function onFileDrop(e) { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f) handleUpload(f); }

async function handleUpload(file) {
  if (!state.selectedDept) { showToast('부서를 먼저 선택해 주세요.', 'info'); return; }
  const area = document.getElementById('uploadArea');
  area.style.opacity = '0.5'; area.style.pointerEvents = 'none';
  try {
    const form = new FormData();
    form.append('department_id', state.selectedDept.id);
    form.append('doc_type', document.getElementById('docTypeSelect').value);
    form.append('file', file);
    await apiFetch('/documents/upload', { method: 'POST', body: form });
    showToast(`${file.name} 업로드 완료`, 'success');
    loadDocuments();
  } catch (e) { showToast('업로드 실패: ' + e.message, 'error'); }
  finally { area.style.opacity = ''; area.style.pointerEvents = ''; }
}

async function deleteDocument(docId) {
  if (!confirm('이 문서를 삭제하시겠습니까?')) return;
  try { await apiFetch(`/documents/${docId}`, { method: 'DELETE' }); showToast('삭제되었습니다.', 'success'); loadDocuments(); }
  catch (e) { showToast('삭제 실패: ' + e.message, 'error'); }
}

async function reprocessDocument(docId) {
  if (!confirm('텍스트를 재추출하고 인덱스를 다시 생성합니다.\n이미지 기반 PDF는 AI OCR로 처리됩니다. 계속하시겠습니까?')) return;
  try {
    showToast('재처리 중... (이미지 PDF는 수초 소요)', 'info');
    const doc = await apiFetch(`/documents/${docId}/reprocess`, { method: 'POST' });
    showToast(`재처리 완료: 청크 ${doc.chunk_count}개 생성됨`, 'success');
    loadDocuments();
  } catch (e) { showToast('재처리 실패: ' + e.message, 'error'); }
}

// ── 원본 파일 열기 (새 탭) ────────────────────────────────
function previewDocument(docId, isShared) {
  const path = isShared ? `/documents/shared/${docId}/file` : `/documents/${docId}/file`;
  const url = `${API}${path}?token=${encodeURIComponent(state.token)}`;
  window.open(url, '_blank');
}

// ── 추출 텍스트 확인 (모달) ───────────────────────────────
async function previewExtractedText(docId) {
  const modal = document.getElementById('docPreviewModal');
  const titleEl = document.getElementById('docPreviewTitle');
  const metaEl = document.getElementById('docPreviewMeta');
  const contentEl = document.getElementById('docPreviewContent');
  titleEl.textContent = '불러오는 중...';
  metaEl.textContent = '';
  contentEl.textContent = '';
  modal.style.display = 'flex';
  try {
    const data = await apiFetch(`/documents/${docId}/content`);
    titleEl.textContent = data.filename || '추출 텍스트 확인';
    metaEl.textContent = `청크 ${data.chunk_count}개 · 추출된 텍스트 (AI가 학습하는 내용)`;
    contentEl.textContent = data.content;
  } catch (e) {
    titleEl.textContent = '오류';
    contentEl.textContent = '불러오기 실패: ' + e.message;
  }
}

function closeDocPreview(e) {
  if (e.target === document.getElementById('docPreviewModal')) {
    document.getElementById('docPreviewModal').style.display = 'none';
  }
}

// ── 수정 노트 ─────────────────────────────────────
async function loadNotes() {
  if (!state.selectedDept) return;
  try {
    const notes = await apiFetch(`/documents/notes?department_id=${state.selectedDept.id}`);
    renderNoteList(notes);
  } catch (e) { /* 조용히 실패 */ }
}

function renderNoteList(notes) {
  const el = document.getElementById('noteList');
  if (!el) return;
  if (!notes.length) {
    el.innerHTML = '<div style="color:#94a3b8;font-size:14px;padding:10px 24px">등록된 수정 노트가 없습니다.</div>';
    return;
  }
  el.innerHTML = notes.map(n => `
    <div class="doc-item" style="align-items:flex-start">
      <div class="doc-icon" style="font-size:18px;margin-top:2px">&#x1F4DD;</div>
      <div class="doc-info" style="flex:1">
        <div class="doc-name">${escHtml(n.topic)}</div>
        <div style="font-size:13px;color:#475569;margin-top:4px;white-space:pre-wrap">${escHtml(n.content)}</div>
        <div class="doc-meta">${formatDate(n.created_at)}</div>
      </div>
      <button class="delete-btn" onclick="deleteNote(${n.id})" title="삭제">&#x1F5D1;</button>
    </div>`).join('');
}

// ── 채팅 내 수정 노트 빠른 등록 ──────────────────────
function toggleChatNotePanel() {
  const panel = document.getElementById('chatNotePanel');
  const isOpen = panel.classList.toggle('open');
  if (isOpen) document.getElementById('chatNoteTopicInput').focus();
}

function closeChatNotePanel() {
  const panel = document.getElementById('chatNotePanel');
  panel.classList.remove('open');
  document.getElementById('chatNoteTopicInput').value = '';
  document.getElementById('chatNoteContentInput').value = '';
}

async function submitChatNote() {
  const topic = document.getElementById('chatNoteTopicInput').value.trim();
  const content = document.getElementById('chatNoteContentInput').value.trim();
  if (!topic || !content) { showToast('주제와 내용을 모두 입력해 주세요.', 'info'); return; }
  if (!state.selectedDept) { showToast('부서가 선택되지 않았습니다.', 'info'); return; }
  try {
    await apiFetch('/documents/notes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ department_id: state.selectedDept.id, topic, content }),
    });
    closeChatNotePanel();
    showToast(`수정 노트 등록 완료 — 다음 질문부터 반영됩니다.`, 'success');
  } catch (e) { showToast('등록 실패: ' + e.message, 'error'); }
}

async function addNote() {
  const topic = document.getElementById('noteTopicInput').value.trim();
  const content = document.getElementById('noteContentInput').value.trim();
  if (!topic || !content) { showToast('주제와 내용을 모두 입력해 주세요.', 'info'); return; }
  if (!state.selectedDept) { showToast('부서를 선택해 주세요.', 'info'); return; }
  try {
    await apiFetch('/documents/notes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ department_id: state.selectedDept.id, topic, content }),
    });
    document.getElementById('noteTopicInput').value = '';
    document.getElementById('noteContentInput').value = '';
    showToast('수정 노트가 등록되었습니다.', 'success');
    loadNotes();
  } catch (e) { showToast('등록 실패: ' + e.message, 'error'); }
}

async function deleteNote(noteId) {
  if (!confirm('이 수정 노트를 삭제하시겠습니까?')) return;
  try {
    await apiFetch(`/documents/notes/${noteId}`, { method: 'DELETE' });
    showToast('삭제되었습니다.', 'success');
    loadNotes();
  } catch (e) { showToast('삭제 실패: ' + e.message, 'error'); }
}

// ── 제안요청서 파일 첨부 ──────────────────────────
async function onRfpFileSelect(e) {
  const file = e.target.files[0];
  e.target.value = '';
  if (!file) return;

  const btn = document.querySelector('.rfp-btn');
  const nameEl = document.getElementById('rfpFileName');
  btn.disabled = true;
  btn.textContent = '추출 중...';
  nameEl.textContent = '';

  try {
    const form = new FormData();
    form.append('file', file);
    const data = await apiFetch('/proposals/extract-rfp', { method: 'POST', body: form });

    document.getElementById('proposalRequirements').value = data.text;
    nameEl.textContent = `✓ ${data.filename}`;
    showToast(`제안요청서를 불러왔습니다. AI가 제목과 배경정보를 분석합니다...`, 'info');

    // RFP 업로드 후 제목·배경 자동 작성
    await suggestProposalFields();
  } catch (e) {
    showToast('파일 처리 실패: ' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.innerHTML = '&#x1F4CE; 제안요청서 파일 첨부';
  }
}

// ── AI 제목·배경 자동 작성 ────────────────────────
async function suggestProposalFields() {
  const requirements = document.getElementById('proposalRequirements').value.trim();
  if (!requirements) { showToast('요구사항을 먼저 입력하거나 파일을 첨부해 주세요.', 'info'); return; }

  const suggestBtn = document.getElementById('suggestBtn');
  const titleSpinner = document.getElementById('titleSpinner');
  const bgSpinner = document.getElementById('bgSpinner');

  suggestBtn.disabled = true;
  suggestBtn.textContent = '분석 중...';
  titleSpinner.style.display = 'inline';
  bgSpinner.style.display = 'inline';

  try {
    const data = await apiFetch('/proposals/suggest-fields', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ requirements }),
    });

    if (data.title)      document.getElementById('proposalTitle').value = data.title;
    if (data.background) document.getElementById('proposalBackground').value = data.background;

    showToast('제목과 배경정보가 자동 작성되었습니다. 내용을 확인 후 수정하세요.', 'success');
  } catch (e) {
    showToast('자동 작성 실패: ' + e.message, 'error');
  } finally {
    suggestBtn.disabled = false;
    suggestBtn.innerHTML = '✨ AI 자동 작성';
    titleSpinner.style.display = 'none';
    bgSpinner.style.display = 'none';
  }
}

// ── 제안서 ───────────────────────────────────────
function refreshProposalDeptCheck() {
  const noDept = document.getElementById('proposalNoDept');
  const content = document.getElementById('proposalContent');
  if (!state.selectedDept) { noDept.style.display = 'flex'; content.style.display = 'none'; }
  else { noDept.style.display = 'none'; content.style.display = 'block'; }
}

function buildRequirementsText() {
  const base = document.getElementById('proposalRequirements').value.trim();
  const clientName = document.getElementById('clientName')?.value.trim() || '';
  const spaceType = document.getElementById('spaceType')?.value.trim() || '';
  const areaSize = document.getElementById('areaSize')?.value.trim() || '';
  const budgetRange = document.getElementById('budgetRange')?.value.trim() || '';
  const parts = [];
  if (clientName)   parts.push(`고객사: ${clientName}`);
  if (spaceType)    parts.push(`공간 유형: ${spaceType}`);
  if (areaSize)     parts.push(`면적/규모: ${areaSize}`);
  if (budgetRange)  parts.push(`예산: ${budgetRange}`);
  if (!parts.length) return base;
  return `[프로젝트 기본 정보]\n${parts.join('\n')}\n\n[요구사항]\n${base}`;
}

function toggleStructuredFields() {
  const body = document.getElementById('structuredFields');
  const arrow = document.getElementById('structuredArrow');
  const isOpen = body.style.display !== 'none';
  body.style.display = isOpen ? 'none' : 'block';
  arrow.innerHTML = isOpen ? '&#x25B6;' : '&#x25BC;';
}

async function generateOutline() {
  if (!state.selectedDept) { showToast('부서를 먼저 선택해 주세요.', 'info'); return; }
  const requirements = buildRequirementsText();
  if (!requirements.trim()) { showToast('요구사항을 입력해 주세요.', 'info'); return; }

  const titleEl = document.getElementById('proposalTitle');
  if (!titleEl.value.trim()) {
    showToast('제목이 비어있어 AI가 자동 작성합니다...', 'info');
    await suggestProposalFields();
    if (!titleEl.value.trim()) titleEl.value = '제안서';
  }
  const title = titleEl.value.trim();
  const btn = document.getElementById('outlineBtn');
  btn.disabled = true; btn.textContent = '생성 중...';
  try {
    const data = await apiFetch('/proposals/generate-outline', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        department_id: state.selectedDept.id,
        title,
        requirements,
        company_background: document.getElementById('proposalBackground').value.trim() || null,
      }),
    });
    document.getElementById('outlineEditor').value = data.outline;
    document.getElementById('outlineSection').style.display = 'block';
    document.getElementById('outlineSection').scrollIntoView({ behavior: 'smooth' });
    showToast('목차가 생성되었습니다. 확인 후 수정하세요.', 'success');
  } catch (e) { showToast('목차 생성 실패: ' + e.message, 'error'); }
  finally { btn.disabled = false; btn.innerHTML = '&#x1F4CB; 1단계: 목차 생성'; }
}

async function generateProposalFromOutline() {
  const outline = document.getElementById('outlineEditor').value.trim();
  if (!outline) { showToast('목차를 먼저 생성해 주세요.', 'info'); return; }
  if (!state.selectedDept) { showToast('부서를 먼저 선택해 주세요.', 'info'); return; }
  const requirements = buildRequirementsText();
  if (!requirements.trim()) { showToast('요구사항을 입력해 주세요.', 'info'); return; }

  const titleEl = document.getElementById('proposalTitle');
  if (!titleEl.value.trim()) {
    showToast('제목이 비어있어 AI가 자동 작성합니다...', 'info');
    await suggestProposalFields();
    if (!titleEl.value.trim()) titleEl.value = '제안서';
  }
  const title = titleEl.value.trim();

  const genBtn = document.getElementById('generateFromOutlineBtn');
  const progressWrap = document.getElementById('sectionProgressWrap');
  const progressFill = document.getElementById('sectionProgressFill');
  const progressPct = document.getElementById('sectionProgressPercent');
  const progressLabel = document.getElementById('sectionProgressLabel');
  const progressDetail = document.getElementById('sectionProgressDetail');

  if (genBtn) { genBtn.disabled = true; genBtn.textContent = '생성 중...'; }
  progressWrap.style.display = 'block';

  const setProgress = (current, total, sectionTitle) => {
    const pct = total > 0 ? Math.round((current / total) * 100) : 0;
    progressFill.style.width = pct + '%';
    progressPct.textContent = pct + '%';
    progressDetail.textContent = `${current} / ${total} 섹션 완료`;
    if (sectionTitle) progressLabel.textContent = `생성 중: ${sectionTitle}`;
  };

  const commonBody = {
    department_id: state.selectedDept.id,
    title,
    requirements: document.getElementById('proposalRequirements').value.trim(),
    outline,
    company_background: document.getElementById('proposalBackground').value.trim() || null,
    client_name: document.getElementById('clientName')?.value.trim() || null,
    space_type: document.getElementById('spaceType')?.value.trim() || null,
    area_size: document.getElementById('areaSize')?.value.trim() || null,
    budget_range: document.getElementById('budgetRange')?.value.trim() || null,
  };

  try {
    // 1. 목차 파싱 (LLM 호출 없음 — 빠름)
    setProgress(0, 1, '목차 분석 중...');
    const parsed = await apiFetch('/proposals/parse-sections', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ outline }),
    });
    const sections = parsed.sections;
    if (!sections || sections.length === 0) {
      showToast('목차에서 섹션을 찾을 수 없습니다. 목차를 확인해 주세요.', 'error');
      return;
    }

    setProgress(0, sections.length, sections[0].title);

    // 2. 섹션별 순차 생성
    const sectionContents = [];
    for (let i = 0; i < sections.length; i++) {
      const sec = sections[i];
      setProgress(i, sections.length, sec.title);
      const res = await apiFetch('/proposals/generate-section', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...commonBody, section_title: sec.title, section_description: sec.description }),
      });
      sectionContents.push(res.content);
      setProgress(i + 1, sections.length, i + 1 < sections.length ? sections[i + 1].title : '완료');
    }

    const fullContent = sectionContents.join('\n\n');

    // 3. 탭 생성 및 표시
    const tabId = Date.now();
    const tab = {
      id: tabId, title, content: fullContent, basedOn: [],
      companyName: state.selectedCompany?.name || '',
      deptName: state.selectedDept?.name || '',
      deptId: state.selectedDept?.id || null,
      requirements,
    };
    state.proposalTabs.push(tab);
    state.activeProposalTabId = tabId;
    state.proposalRaw = fullContent;
    saveProposalTabs();
    document.getElementById('proposalResult').style.display = 'block';
    renderProposalTabs();
    renderActiveProposalTab();
    document.getElementById('proposalResult').scrollIntoView({ behavior: 'smooth' });
    showToast(`제안서가 생성되었습니다. (${sections.length}개 섹션)`, 'success');
    loadSavedProposals();
  } catch (e) {
    showToast('생성 실패: ' + e.message, 'error');
  } finally {
    if (genBtn) { genBtn.disabled = false; genBtn.innerHTML = '&#x1F4DD; 2단계: 본문 생성'; }
    progressWrap.style.display = 'none';
  }
}

async function generateProposal() {
  if (!state.selectedDept) { showToast('부서를 먼저 선택해 주세요.', 'info'); return; }
  const requirements = buildRequirementsText();
  if (!requirements.trim()) { showToast('요구사항을 입력하거나 제안요청서 파일을 첨부해 주세요.', 'info'); return; }

  const titleEl = document.getElementById('proposalTitle');
  if (!titleEl.value.trim()) {
    showToast('제목이 비어있어 AI가 자동 작성합니다...', 'info');
    await suggestProposalFields();
    if (!titleEl.value.trim()) titleEl.value = '제안서';
  }
  const title = titleEl.value.trim();

  const genBtn = document.getElementById('generateBtn');
  if (genBtn) { genBtn.disabled = true; genBtn.textContent = '생성 중...'; }

  try {
    const data = await apiFetch('/proposals/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        department_id: state.selectedDept.id,
        title,
        requirements: document.getElementById('proposalRequirements').value.trim(),
        company_background: document.getElementById('proposalBackground').value.trim() || null,
        outline: null,
        client_name: document.getElementById('clientName')?.value.trim() || null,
        space_type: document.getElementById('spaceType')?.value.trim() || null,
        area_size: document.getElementById('areaSize')?.value.trim() || null,
        budget_range: document.getElementById('budgetRange')?.value.trim() || null,
      }),
    });
    const tabId = Date.now();
    const tab = {
      id: tabId,
      title,
      content: data.content,
      basedOn: data.based_on || [],
      companyName: state.selectedCompany?.name || '',
      deptName: state.selectedDept?.name || '',
      deptId: state.selectedDept?.id || null,
      requirements,
    };
    state.proposalTabs.push(tab);
    state.activeProposalTabId = tabId;
    state.proposalRaw = data.content;
    saveProposalTabs();
    document.getElementById('proposalResult').style.display = 'block';
    renderProposalTabs();
    renderActiveProposalTab();
    document.getElementById('proposalResult').scrollIntoView({ behavior: 'smooth' });
    showToast('제안서가 생성되었습니다.', 'success');
    loadSavedProposals();
  } catch (e) { showToast('생성 실패: ' + e.message, 'error'); }
  finally {
    if (genBtn) { genBtn.disabled = false; genBtn.innerHTML = '&#x1F4DD; 바로 생성'; }
  }
}

function copyProposal() {
  const tab = state.proposalTabs.find(t => t.id === state.activeProposalTabId);
  const content = tab ? tab.content : state.proposalRaw;
  if (!content) return;
  navigator.clipboard.writeText(content).then(() => showToast('클립보드에 복사되었습니다.', 'success')).catch(() => showToast('복사 실패', 'error'));
}

async function downloadPptx() {
  const tab = state.proposalTabs.find(t => t.id === state.activeProposalTabId);
  if (!tab?.content) return;
  const title = tab.title || document.getElementById('proposalTitle').value || '제안서';
  const btn = document.getElementById('pptxBtn');
  btn.disabled = true;
  btn.textContent = '생성 중...';
  try {
    const res = await fetch('/api/proposals/to-pptx', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${state.token}`,
      },
      body: JSON.stringify({
        content: tab.content,
        title,
        company_name: tab.companyName || state.selectedCompany?.name || '',
        dept_name: tab.deptName || state.selectedDept?.name || '',
        department_id: tab.deptId || state.selectedDept?.id || null,
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: 'PPTX 생성 실패' }));
      throw new Error(err.detail);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${title}.pptx`;
    a.click();
    URL.revokeObjectURL(url);
    showToast('PPTX 파일이 다운로드됩니다.', 'success');
  } catch (e) {
    showToast('PPTX 생성 실패: ' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.innerHTML = '&#x1F4CA; PPTX';
  }
}

// ── 섹션 재생성 ──────────────────────────────────────
function openSectionRegenModal(btn) {
  state.regenSectionIdx = parseInt(btn.dataset.idx);
  state.regenSectionTitle = btn.dataset.title;
  document.getElementById('sectionRegenTitle').textContent = btn.dataset.title;
  document.getElementById('sectionRegenInstruction').value = '';
  document.getElementById('sectionRegenModal').style.display = 'flex';
}

function closeSectionRegenModal(e) {
  if (e.target === document.getElementById('sectionRegenModal'))
    document.getElementById('sectionRegenModal').style.display = 'none';
}

async function submitSectionRegen() {
  const tab = state.proposalTabs.find(t => t.id === state.activeProposalTabId);
  if (!tab) return;
  const instruction = document.getElementById('sectionRegenInstruction').value.trim();
  const btn = document.getElementById('sectionRegenBtn');
  btn.disabled = true; btn.textContent = '재생성 중...';
  const sections = splitProposalSections(tab.content);
  const sectionContent = sections[state.regenSectionIdx] || '';
  try {
    const data = await apiFetch('/proposals/regenerate-section', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        department_id: tab.deptId || state.selectedDept?.id,
        section_title: state.regenSectionTitle,
        section_content: sectionContent,
        full_requirements: tab.requirements || '',
        instruction: instruction || null,
      }),
    });
    sections[state.regenSectionIdx] = data.content;
    tab.content = sections.join('\n');
    state.proposalRaw = tab.content;
    saveProposalTabs();
    renderActiveProposalTab();
    document.getElementById('sectionRegenModal').style.display = 'none';
    showToast('섹션이 재생성되었습니다.', 'success');
  } catch (e) { showToast('재생성 실패: ' + e.message, 'error'); }
  finally { btn.disabled = false; btn.innerHTML = '&#x1F504; 재생성'; }
}

async function saveCurrentProposal() {
  const tab = state.proposalTabs.find(t => t.id === state.activeProposalTabId);
  if (!tab?.content) { showToast('저장할 제안서가 없습니다.', 'info'); return; }

  const deptId = tab.deptId || state.selectedDept?.id;
  if (!deptId) { showToast('부서를 선택해 주세요.', 'info'); return; }

  const btn = document.getElementById('saveProposalBtn');
  if (btn) { btn.disabled = true; btn.textContent = '저장 중...'; }
  try {
    await apiFetch('/proposals/save', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        department_id: deptId,
        title: tab.title,
        content: tab.content,
        based_on: tab.basedOn || [],
      }),
    });
    showToast('제안서가 저장되었습니다.', 'success');
    loadSavedProposals();
  } catch (e) { showToast('저장 실패: ' + e.message, 'error'); }
  finally {
    if (btn) { btn.disabled = false; btn.innerHTML = '&#x1F4BE; 저장'; }
  }
}

// ── 저장된 제안서 ─────────────────────────────────
function toggleSavedProposalsPanel() {
  document.getElementById('savedProposalsPanel')?.classList.toggle('mobile-open');
}

async function loadSavedProposals() {
  if (!state.selectedDept) { renderSavedProposalList([]); return; }
  try {
    state.savedProposals = await apiFetch('/proposals/saved');
    renderSavedProposalList(state.savedProposals);
  } catch { state.savedProposals = []; renderSavedProposalList([]); }
}

function renderSavedProposalList(proposals) {
  const el = document.getElementById('savedProposalList');
  if (!el) return;
  if (!proposals.length) {
    el.innerHTML = '<div style="font-size:12px;color:#94a3b8;padding:6px 4px">저장된 제안서 없음</div>';
    return;
  }
  const canDelete = ['super_admin', 'dept_admin'].includes(state.currentUser?.role);
  el.innerHTML = proposals.map(p => `
    <div class="session-item" onclick="selectSavedProposal(${p.id})">
      <div style="flex:1;min-width:0">
        <div class="session-item-title" title="${escHtml(p.title)}">${escHtml(p.title)}</div>
        <div style="font-size:10px;color:#94a3b8;margin-top:2px">${formatDate(p.created_at)}</div>
      </div>
      ${canDelete ? `<button class="session-del-btn" onclick="event.stopPropagation();deleteSavedProposal(${p.id})" title="삭제">&#x2715;</button>` : ''}
    </div>`).join('');
}

function selectSavedProposal(id) {
  const proposal = state.savedProposals.find(p => p.id === id);
  if (!proposal) return;
  if (isMobile()) document.getElementById('savedProposalsPanel')?.classList.remove('mobile-open');

  // 이미 탭에 있으면 전환
  const existing = state.proposalTabs.find(t => t.savedId === id);
  if (existing) {
    switchProposalTab(existing.id);
    document.getElementById('proposalResult').style.display = 'block';
    return;
  }

  let basedOn = [];
  try { basedOn = JSON.parse(proposal.based_on || '[]'); } catch {}
  const tabId = Date.now();
  const tab = {
    id: tabId,
    savedId: id,
    title: proposal.title,
    content: proposal.content,
    basedOn,
    companyName: state.selectedCompany?.name || '',
    deptName: state.selectedDept?.name || '',
    deptId: proposal.department_id,
    requirements: '',
  };
  state.proposalTabs.push(tab);
  state.activeProposalTabId = tabId;
  state.proposalRaw = proposal.content;
  saveProposalTabs();
  document.getElementById('proposalResult').style.display = 'block';
  renderProposalTabs();
  renderActiveProposalTab();
  document.getElementById('proposalResult').scrollIntoView({ behavior: 'smooth' });
}

async function deleteSavedProposal(id) {
  if (!confirm('이 제안서를 삭제하시겠습니까?')) return;
  try {
    await apiFetch(`/proposals/saved/${id}`, { method: 'DELETE' });
    showToast('삭제되었습니다.', 'success');
    await loadSavedProposals();
  } catch (e) { showToast('삭제 실패: ' + e.message, 'error'); }
}

// ── 관리 탭 ──────────────────────────────────────
async function refreshAdmin() {
  if (state.currentUser?.role === 'super_admin') {
    await refreshOrgAdmin();
  }
  await refreshUserAdmin();
  await _populateReindexDeptSelect();
  await initChatLogSection();
}

async function _populateReindexDeptSelect() {
  const sel = document.getElementById('reindexDeptSelect');
  if (!sel) return;
  try {
    // 모든 부서 목록을 가져와 셀렉트에 채우기
    const allDepts = [];
    for (const co of state.companies) {
      const depts = await apiFetch(`/departments/?company_id=${co.id}`);
      depts.forEach(d => allDepts.push({ ...d, companyName: co.name }));
    }
    sel.innerHTML = '<option value="">-- 부서 선택 --</option>';
    allDepts.forEach(d => {
      sel.innerHTML += `<option value="${d.id}">${escHtml(d.companyName)} > ${escHtml(d.name)}</option>`;
    });
    // dept_admin은 자신의 부서만
    if (state.currentUser?.role === 'dept_admin' && state.currentUser?.department_id) {
      sel.innerHTML = `<option value="${state.currentUser.department_id}">내 부서</option>`;
    }
  } catch { /* silent */ }
}

async function reindexAllDocuments() {
  const sel = document.getElementById('reindexDeptSelect');
  const deptId = parseInt(sel?.value);
  if (!deptId) { showToast('재색인할 부서를 선택해 주세요.', 'info'); return; }
  if (!confirm('선택한 부서의 모든 문서를 재처리합니다.\n문서 수에 따라 수 분이 걸릴 수 있습니다.\n계속하시겠습니까?')) return;

  const btn = document.getElementById('reindexBtn');
  const status = document.getElementById('reindexStatus');
  btn.disabled = true;
  btn.textContent = '재색인 중...';
  status.style.display = 'block';
  status.style.background = '#f0f7ff';
  status.style.color = '#1d4ed8';
  status.textContent = '⏳ 문서를 재처리하고 있습니다. 완료될 때까지 기다려 주세요...';

  try {
    const form = new FormData();
    form.append('department_id', deptId);
    const result = await apiFetch('/documents/reprocess-all', { method: 'POST', body: form });
    status.style.background = '#f0fdf4';
    status.style.color = '#15803d';
    status.innerHTML = `✅ 재색인 완료 — 성공 <strong>${result.success}</strong>개 / 실패 <strong>${result.failed}</strong>개 (총 ${result.total}개)`;
    showToast('전체 재색인이 완료되었습니다.', 'success');
  } catch (e) {
    status.style.background = '#fee2e2';
    status.style.color = '#b91c1c';
    status.textContent = '❌ 오류: ' + e.message;
    showToast('재색인 실패: ' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '전체 재색인 시작';
  }
}

async function refreshOrgAdmin() {
  try {
    state.companies = await apiFetch('/companies/');
    renderAdminCompanies();
    const adminSel = document.getElementById('adminCompanySelect');
    if (adminSel) {
      adminSel.innerHTML = '<option value="">-- 관계사 선택 --</option>';
      state.companies.forEach(c => { adminSel.innerHTML += `<option value="${c.id}">${escHtml(c.name)}</option>`; });
    }
    const mainSel = document.getElementById('companySelect');
    if (mainSel) {
      const prev = mainSel.value;
      mainSel.innerHTML = '<option value="">-- 선택 --</option>';
      state.companies.forEach(c => { mainSel.innerHTML += `<option value="${c.id}" ${c.id == prev ? 'selected' : ''}>${escHtml(c.name)}</option>`; });
    }
    await loadAdminDepts();
    await populateUserDeptSelect();
  } catch (e) { showToast('관리 데이터 로드 실패: ' + e.message, 'error'); }
}

function renderAdminCompanies() {
  const el = document.getElementById('adminCompanyList');
  if (!el) return;
  if (!state.companies.length) { el.innerHTML = '<div style="color:#94a3b8;font-size:13px">등록된 관계사 없음</div>'; return; }
  el.innerHTML = state.companies.map(c => `
    <div class="admin-item">
      <div class="admin-item-info"><div class="admin-item-name">${escHtml(c.name)}</div>${c.description ? `<div class="admin-item-desc">${escHtml(c.description)}</div>` : ''}</div>
      <button class="delete-btn" onclick="deleteCompany(${c.id})">&#x2715;</button>
    </div>`).join('');
}

async function loadAdminDepts() {
  const companyId = document.getElementById('adminCompanySelect')?.value;
  try {
    const depts = await apiFetch(`/departments/${companyId ? '?company_id=' + companyId : ''}`);
    renderAdminDepts(depts);
  } catch { /* silent */ }
}

function renderAdminDepts(depts) {
  const el = document.getElementById('adminDeptList');
  if (!el) return;
  if (!depts.length) { el.innerHTML = '<div style="color:#94a3b8;font-size:13px">등록된 부서 없음</div>'; return; }
  el.innerHTML = depts.map(d => {
    const co = state.companies.find(c => c.id === d.company_id);
    return `<div class="admin-item">
      <div class="admin-item-info">
        <div class="admin-item-name">${escHtml(d.name)}</div>
        <div class="admin-item-desc">${co ? escHtml(co.name) : ''}${d.description ? ' · ' + escHtml(d.description) : ''}</div>
      </div>
      <button class="delete-btn" onclick="deleteDepartment(${d.id})">&#x2715;</button>
    </div>`;
  }).join('');
}

async function createCompany() {
  const name = document.getElementById('newCompanyName').value.trim();
  if (!name) { showToast('관계사 이름을 입력하세요.', 'info'); return; }
  try {
    await apiFetch('/companies/', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, description: document.getElementById('newCompanyDesc').value.trim() || null }) });
    document.getElementById('newCompanyName').value = '';
    document.getElementById('newCompanyDesc').value = '';
    showToast('관계사가 추가되었습니다.', 'success');
    await refreshOrgAdmin();
  } catch (e) { showToast(e.message, 'error'); }
}

async function createDepartment() {
  const companyId = parseInt(document.getElementById('adminCompanySelect').value);
  if (!companyId) { showToast('관계사를 선택하세요.', 'info'); return; }
  const name = document.getElementById('newDeptName').value.trim();
  if (!name) { showToast('부서 이름을 입력하세요.', 'info'); return; }
  try {
    await apiFetch('/departments/', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ company_id: companyId, name, description: document.getElementById('newDeptDesc').value.trim() || null }) });
    document.getElementById('newDeptName').value = '';
    document.getElementById('newDeptDesc').value = '';
    showToast('부서가 추가되었습니다.', 'success');
    await refreshOrgAdmin();
  } catch (e) { showToast(e.message, 'error'); }
}

async function deleteCompany(id) {
  if (!confirm('관계사를 삭제하면 하위 부서와 문서가 모두 삭제됩니다. 계속하시겠습니까?')) return;
  try { await apiFetch(`/companies/${id}`, { method: 'DELETE' }); showToast('삭제되었습니다.', 'success'); await refreshOrgAdmin(); await loadCompanies(); }
  catch (e) { showToast(e.message, 'error'); }
}

async function deleteDepartment(id) {
  if (!confirm('부서를 삭제하면 관련 문서가 모두 삭제됩니다. 계속하시겠습니까?')) return;
  try { await apiFetch(`/departments/${id}`, { method: 'DELETE' }); showToast('삭제되었습니다.', 'success'); await refreshOrgAdmin(); }
  catch (e) { showToast(e.message, 'error'); }
}

// ── 사용자 관리 ───────────────────────────────────
async function populateUserDeptSelect() {
  const wrap = document.getElementById('newUserDeptWrap');
  const listEl = document.getElementById('newUserDeptList');
  if (!wrap || !listEl) return;
  try {
    const depts = await apiFetch('/departments/');
    state.allDepartments = depts; // 사용자 목록에서 부서명 표시에 활용
    if (!depts.length) { listEl.innerHTML = '<span style="color:#64748b;font-size:12px">등록된 부서 없음</span>'; return; }
    listEl.innerHTML = depts.map(d => {
      const co = state.companies.find(c => c.id === d.company_id);
      const label = (co ? escHtml(co.name) + ' > ' : '') + escHtml(d.name);
      return `<label style="display:flex;align-items:center;gap:5px;font-size:12px;cursor:pointer;white-space:nowrap;padding:3px 8px;border-radius:4px;border:1px solid var(--border);background:var(--surface,#fff);color:var(--text,#1e293b)">
        <input type="checkbox" class="newUserDeptChk" value="${d.id}" style="cursor:pointer"> ${label}
      </label>`;
    }).join('');
  } catch { listEl.innerHTML = '<span style="color:#ef4444;font-size:12px">부서 로드 실패</span>'; }
}

function onNewUserRoleChange() {
  const role = document.getElementById('newUserRole')?.value;
  const deptWrap = document.getElementById('newUserDeptWrap');
  const tabWrap = document.getElementById('newUserTabWrap');
  const isAdmin = role === 'super_admin';
  if (deptWrap) deptWrap.style.display = isAdmin ? 'none' : 'block';
  if (tabWrap) tabWrap.style.display = isAdmin ? 'none' : 'block';
}

async function refreshUserAdmin() {
  try {
    const users = await apiFetch('/users/');
    state.allUsers = users;
    renderUserDeptFilterBtns();
    filterUserList();
    if (state.currentUser?.role === 'super_admin') {
      await populateUserDeptSelect();
      renderUserDeptFilterBtns();  // 부서 목록 로드 완료 후 버튼 재렌더
      document.getElementById('newUserDeptWrap')?.setAttribute('style', 'margin-top:8px;display:block');
      document.getElementById('newUserTabWrap')?.setAttribute('style', 'margin-top:8px;display:block');
    } else {
      // dept_admin: 역할·부서·탭 선택 숨기기
      document.getElementById('newUserDeptWrap')?.setAttribute('style', 'margin-top:8px;display:none');
      document.getElementById('newUserTabWrap')?.setAttribute('style', 'margin-top:8px;display:none');
      document.getElementById('newUserRole')?.setAttribute('style', 'display:none');
      document.getElementById('superAdminOption')?.setAttribute('style', 'display:none');
    }
  } catch (e) { showToast('사용자 목록 로드 실패: ' + e.message, 'error'); }
}

let _userDeptFilter = null;  // null = 전체, number = 특정 부서 id

function renderUserDeptFilterBtns() {
  const wrap = document.getElementById('userDeptFilterBtns');
  if (!wrap) return;
  const deptLookup = state.allDepartments.length ? state.allDepartments : state.departments;
  // 현재 사용자 목록에 실제 등록된 부서만 추출
  const usedDeptIds = new Set(state.allUsers.flatMap(u => u.department_ids || []));
  const visibleDepts = deptLookup.filter(d => usedDeptIds.has(d.id));

  const btnStyle = (active) =>
    `padding:3px 10px;border-radius:12px;border:1px solid var(--border);font-size:11px;cursor:pointer;` +
    (active ? `background:var(--accent);color:#fff;` : `background:var(--surface);color:var(--text);`);

  let html = `<button style="${btnStyle(_userDeptFilter === null)}" onclick="setUserDeptFilter(null)">전체</button>`;
  visibleDepts.forEach(d => {
    html += `<button style="${btnStyle(_userDeptFilter === d.id)}" onclick="setUserDeptFilter(${d.id})">${escHtml(d.name)}</button>`;
  });
  wrap.innerHTML = html;
}

function setUserDeptFilter(deptId) {
  _userDeptFilter = deptId;
  renderUserDeptFilterBtns();
  filterUserList();
}

function filterUserList() {
  const q = (document.getElementById('userSearchInput')?.value || '').toLowerCase().trim();
  let filtered = state.allUsers;

  // 부서 필터
  if (_userDeptFilter !== null) {
    filtered = filtered.filter(u => (u.department_ids || []).includes(_userDeptFilter));
  }

  // 이름/아이디 검색
  if (q) {
    filtered = filtered.filter(u =>
      (u.username || '').toLowerCase().includes(q) ||
      (u.display_name || '').toLowerCase().includes(q));
  }

  // 건수 표시
  const countEl = document.getElementById('userListCount');
  if (countEl) {
    const total = state.allUsers.length;
    countEl.textContent = filtered.length === total ? `전체 ${total}명` : `${filtered.length}명 / 전체 ${total}명`;
  }

  renderUserList(filtered);
}

function renderUserList(users) {
  const el = document.getElementById('userList');
  if (!el) return;
  if (!users.length) { el.innerHTML = '<div style="color:#94a3b8;font-size:13px">등록된 사용자 없음</div>'; return; }
  el.innerHTML = users.map(u => {
    const roleLabel = { super_admin: '최고관리자', dept_admin: '부서관리자', user: '일반사용자' }[u.role] || u.role;
    const canDelete = u.id !== state.currentUser?.id;
    // 부서 이름 목록 표시 (allDepartments 우선, 없으면 departments 사용)
    const deptLookup = state.allDepartments.length ? state.allDepartments : state.departments;
    const deptBadges = (u.department_ids || []).map(did => {
      const dept = deptLookup.find(d => d.id === did);
      const name = dept ? escHtml(dept.name) : `부서#${did}`;
      return `<span style="font-size:10px;padding:1px 6px;border-radius:3px;background:rgba(125,211,252,0.15);color:#38bdf8;font-weight:500">${name}</span>`;
    }).join(' ');
    const canEditDepts = state.currentUser?.role === 'super_admin' && u.role !== 'super_admin';
    // 탭 접근 뱃지
    const TAB_LABELS = { chat: '채팅', docs: '문서', proposal: '제안서', catalog: '카탈로그', quote: '견적서', hotel: '세미나 견적서 발급', seminar: '세미나 견적서', layout: '레이아웃 자동화' };
    const tabBadge = (() => {
      if (u.role === 'super_admin') return '';
      const allowed = u.allowed_tabs ? u.allowed_tabs.split(',').map(t => t.trim()).filter(Boolean) : [];
      if (allowed.length === 0) return '<span style="font-size:10px;padding:1px 6px;border-radius:3px;background:rgba(34,211,238,0.15);color:#22d3ee;font-weight:500">전체탭</span>';
      return allowed.map(t => `<span style="font-size:10px;padding:1px 6px;border-radius:3px;background:rgba(129,140,248,0.15);color:#818cf8;font-weight:500">${TAB_LABELS[t] || t}</span>`).join(' ');
    })();
    return `<div class="admin-item">
      <div class="admin-item-info">
        <div class="admin-item-name">${escHtml(u.display_name || u.username)} <span style="font-weight:400;color:#94a3b8">(${escHtml(u.username)})</span> ${tabBadge} ${deptBadges}</div>
        <div class="admin-item-desc"><span class="role-badge ${u.role}" style="font-size:10px">${roleLabel}</span> ${!u.is_active ? '<span style="color:#ef4444">비활성</span>' : ''} ${u.must_change_password ? '<span style="color:#f59e0b;font-size:10px;font-weight:600">⚠ 비밀번호 변경 필요</span>' : ''}</div>
      </div>
      <div class="admin-item-actions">
        ${canEditDepts ? `<button class="edit-btn" data-uid="${u.id}" data-uname="${escHtml(u.username)}" data-depts="${escHtml(JSON.stringify(u.department_ids || []))}" onclick="openDeptsModalBtn(this)" title="부서 편집">&#x1F3E2;</button>` : ''}
        ${u.role !== 'super_admin' ? `<button class="edit-btn" data-uid="${u.id}" data-uname="${escHtml(u.username)}" data-tabs="${escHtml(u.allowed_tabs || '')}" onclick="openTabsModalBtn(this)" title="탭 설정">&#x1F4CB;</button>` : ''}
        <button class="edit-btn" data-uid="${u.id}" data-uname="${escHtml(u.username)}" onclick="openPwModalBtn(this)" title="비밀번호 변경">&#x1F511;</button>
        ${canDelete ? `<button class="delete-btn" onclick="deleteUser(${u.id})" title="삭제">&#x2715;</button>` : ''}
      </div>
    </div>`;
  }).join('');
}

async function createUser() {
  const username = document.getElementById('newUsername').value.trim();
  const password = document.getElementById('newUserPw').value;
  const displayName = document.getElementById('newDisplayName').value.trim();
  if (!username || !password) { showToast('아이디와 비밀번호를 입력하세요.', 'info'); return; }

  let role = document.getElementById('newUserRole')?.value || 'user';
  let deptIds = [];

  if (state.currentUser?.role === 'dept_admin') {
    role = 'user';
    deptIds = [state.currentUser.department_id];
  } else if (role !== 'super_admin') {
    // 체크박스에서 선택된 부서 ID 수집
    document.querySelectorAll('.newUserDeptChk:checked').forEach(chk => {
      const id = parseInt(chk.value);
      if (id) deptIds.push(id);
    });
  }

  if (role !== 'super_admin' && deptIds.length === 0) { showToast('부서를 하나 이상 선택해 주세요.', 'info'); return; }

  // 탭 설정 수집 (super_admin은 탭 제한 없음)
  let allowedTabs = null;
  if (role !== 'super_admin') {
    const tabIds = ['newTabChat', 'newTabDocs', 'newTabProposal', 'newTabCatalog', 'newTabQuote', 'newTabHotel', 'newTabSeminar', 'newTabLayout'];
    const selected = tabIds.filter(id => document.getElementById(id)?.checked).map(id => document.getElementById(id).value);
    // 7개 모두 선택 시 null (전체 허용), 일부만 선택 시 콤마 구분 문자열
    allowedTabs = selected.length === 8 ? null : (selected.length > 0 ? selected.join(',') : null);
  }

  try {
    await apiFetch('/users/', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password, display_name: displayName || null, role, department_ids: deptIds, allowed_tabs: allowedTabs }) });
    document.getElementById('newUsername').value = '';
    document.getElementById('newDisplayName').value = '';
    document.getElementById('newUserPw').value = '';
    // 체크박스 초기화 (부서: 해제, 탭: 전체 체크로 복원)
    document.querySelectorAll('.newUserDeptChk').forEach(chk => { chk.checked = false; });
    ['newTabChat', 'newTabDocs', 'newTabProposal', 'newTabCatalog', 'newTabQuote', 'newTabHotel', 'newTabSeminar', 'newTabLayout'].forEach(id => {
      const el = document.getElementById(id); if (el) el.checked = true;
    });
    showToast('사용자가 추가되었습니다.', 'success');
    await refreshUserAdmin();
  } catch (e) { showToast(e.message, 'error'); }
}

// ── data-attribute 버튼 래퍼 (onclick 특수문자 안전 처리) ──
function openDeptsModalBtn(btn) {
  const uid = parseInt(btn.dataset.uid);
  const uname = btn.dataset.uname;
  const depts = JSON.parse(btn.dataset.depts || '[]');
  openDeptsModal(uid, uname, depts);
}
function openTabsModalBtn(btn) {
  openTabsModal(parseInt(btn.dataset.uid), btn.dataset.uname, btn.dataset.tabs || '');
}
function openPwModalBtn(btn) {
  openPwModal(parseInt(btn.dataset.uid), btn.dataset.uname);
}

// ── 부서 편집 모달 ────────────────────────────────
async function openDeptsModal(userId, username, currentDeptIds) {
  state.deptsModalUserId = userId;
  document.getElementById('deptsModalUsername').textContent = `대상: ${username}`;
  const listEl = document.getElementById('deptsModalList');
  listEl.innerHTML = '<span style="color:#64748b;font-size:12px">로딩 중...</span>';
  document.getElementById('deptsModal').style.display = 'flex';
  try {
    const depts = await apiFetch('/departments/');
    if (!depts.length) { listEl.innerHTML = '<span style="color:#64748b;font-size:12px">등록된 부서 없음</span>'; return; }
    listEl.innerHTML = depts.map(d => {
      const co = state.companies.find(c => c.id === d.company_id);
      const label = (co ? escHtml(co.name) + ' > ' : '') + escHtml(d.name);
      const checked = currentDeptIds.includes(d.id) ? 'checked' : '';
      return `<label style="display:flex;align-items:center;gap:5px;font-size:12px;cursor:pointer;white-space:nowrap;padding:3px 8px;border-radius:4px;border:1px solid var(--border);background:var(--surface,#fff);color:var(--text,#1e293b)">
        <input type="checkbox" class="deptsModalChk" value="${d.id}" ${checked} style="cursor:pointer"> ${label}
      </label>`;
    }).join('');
  } catch { listEl.innerHTML = '<span style="color:#ef4444;font-size:12px">부서 로드 실패</span>'; }
}

function closeDeptsModal(e) {
  if (e.target === document.getElementById('deptsModal')) document.getElementById('deptsModal').style.display = 'none';
}

async function submitDeptsUpdate() {
  const deptIds = [];
  document.querySelectorAll('.deptsModalChk:checked').forEach(chk => {
    const id = parseInt(chk.value);
    if (id) deptIds.push(id);
  });
  if (deptIds.length === 0) { showToast('부서를 하나 이상 선택해 주세요.', 'info'); return; }
  try {
    await apiFetch(`/users/${state.deptsModalUserId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ department_ids: deptIds }),
    });
    document.getElementById('deptsModal').style.display = 'none';
    showToast('부서가 업데이트되었습니다.', 'success');
    await refreshUserAdmin();
  } catch (e) { showToast(e.message, 'error'); }
}

async function deleteUser(id) {
  if (!confirm('사용자를 삭제하시겠습니까?')) return;
  try { await apiFetch(`/users/${id}`, { method: 'DELETE' }); showToast('삭제되었습니다.', 'success'); await refreshUserAdmin(); }
  catch (e) { showToast(e.message, 'error'); }
}

function openTabsModal(userId, username, currentTabs) {
  state.tabsModalUserId = userId;
  document.getElementById('tabsModalUsername').textContent = `탭 설정: ${username}`;
  const tabs = currentTabs ? currentTabs.split(',').map(t => t.trim()).filter(Boolean) : [];
  ['chat', 'docs', 'proposal', 'catalog', 'quote', 'hotel', 'seminar', 'layout'].forEach(t => {
    const cb = document.getElementById(`tabsCb-${t}`);
    if (cb) cb.checked = tabs.length === 0 || tabs.includes(t);
  });
  document.getElementById('tabsModal').style.display = 'flex';
}

function closeTabsModal(e) {
  if (!e || e.target === document.getElementById('tabsModal'))
    document.getElementById('tabsModal').style.display = 'none';
}

async function saveUserTabs() {
  const selected = ['chat', 'docs', 'proposal', 'catalog', 'quote', 'hotel', 'seminar', 'layout']
    .filter(t => document.getElementById(`tabsCb-${t}`)?.checked);
  const allowedTabs = selected.length === 8 ? '' : selected.join(',');
  try {
    const updatedUser = await apiFetch(`/users/${state.tabsModalUserId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ allowed_tabs: allowedTabs }),
    });
    document.getElementById('tabsModal').style.display = 'none';
    // 현재 로그인한 사용자 자신의 탭이 변경된 경우 즉시 반영
    if (updatedUser && state.currentUser && updatedUser.id === state.currentUser.id) {
      state.currentUser = updatedUser;
      applyRoleUI(updatedUser);
    }
    showToast('탭 설정이 저장되었습니다.', 'success');
    await refreshUserAdmin();
  } catch (e) { showToast(e.message, 'error'); }
}

function openPwModal(userId, username) {
  state.pwModalUserId = userId;
  document.getElementById('pwModalUsername').textContent = `대상: ${username}`;
  document.getElementById('pwModalInput').value = '';
  document.getElementById('pwModal').style.display = 'flex';
}

function closePwModal(e) {
  if (e.target === document.getElementById('pwModal')) document.getElementById('pwModal').style.display = 'none';
}

async function submitPasswordChange() {
  const pw = document.getElementById('pwModalInput').value;
  if (!pw) { showToast('새 비밀번호를 입력하세요.', 'info'); return; }
  try {
    await apiFetch(`/users/${state.pwModalUserId}/password`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ new_password: pw }) });
    document.getElementById('pwModal').style.display = 'none';
    showToast('비밀번호가 변경되었습니다.', 'success');
  } catch (e) { showToast(e.message, 'error'); }
}

// ── API 헬퍼 ─────────────────────────────────────
async function apiFetch(path, options = {}) {
  const isFormData = options.body instanceof FormData;
  // FormData는 Content-Type을 브라우저가 자동 설정(multipart boundary 포함)하므로 수동 지정 금지
  const headers = isFormData ? {} : { ...(options.headers || {}) };
  if (state.token) headers['Authorization'] = `Bearer ${state.token}`;
  const res = await fetch(API + path, { ...options, headers });
  if (res.status === 401) {
    localStorage.removeItem('ai_token');
    state.token = null;
    showLoginScreen();
    throw new Error('세션이 만료되었습니다. 다시 로그인해 주세요.');
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || '요청 실패');
  }
  if (res.status === 204) return null;
  return res.json();
}

// ── 유틸 ─────────────────────────────────────────
function renderMarkdown(text) {
  if (!text) return '';
  return text
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/```[\w]*\n?([\s\S]*?)```/g, '<pre><code>$1</code></pre>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/^### (.+)$/gm, '<h3>$1</h3>')
    .replace(/^## (.+)$/gm, '<h2>$1</h2>')
    .replace(/^# (.+)$/gm, '<h1>$1</h1>')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*(.+?)\*/g, '<em>$1</em>')
    .replace(/^[-*] (.+)$/gm, '<li>$1</li>')
    .replace(/\n/g, '<br>');
}

function escHtml(str) {
  return String(str).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function formatDate(iso) {
  const d = new Date(iso);
  return `${d.getFullYear()}.${String(d.getMonth()+1).padStart(2,'0')}.${String(d.getDate()).padStart(2,'0')}`;
}

let toastTimer;
function showToast(msg, type = 'info') {
  const el = document.getElementById('toast');
  el.textContent = msg; el.className = `toast show ${type}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 3200);
}

// ── 제안서 탭 ──────────────────────────────────────
function renderProposalTabs() {
  const list = document.getElementById('proposalTabList');
  if (!list) return;
  list.innerHTML = state.proposalTabs.map((tab, i) =>
    `<div class="proposal-tab${tab.id === state.activeProposalTabId ? ' active' : ''}" onclick="switchProposalTab(${tab.id})">
      <span class="proposal-tab-title" title="${escHtml(tab.title)}">${escHtml(tab.title || '제안서 ' + (i + 1))}</span>
      <button class="proposal-tab-close" onclick="event.stopPropagation();closeProposalTab(${tab.id})">&#x00D7;</button>
    </div>`
  ).join('');
}

function splitProposalSections(text) {
  const lines = text.split('\n');
  const sections = [];
  let current = [];
  for (const line of lines) {
    if (/^## /.test(line) && current.length > 0) {
      sections.push(current.join('\n'));
      current = [line];
    } else {
      current.push(line);
    }
  }
  if (current.length > 0) sections.push(current.join('\n'));
  return sections.filter(s => s.trim());
}

function renderProposalWithSections(raw) {
  const sections = splitProposalSections(raw);
  if (sections.length <= 1) {
    return `<div class="proposal-section-block"><div class="section-content">${renderMarkdown(raw)}</div></div>`;
  }
  return sections.map((section, idx) => {
    const firstLine = section.trimStart().split('\n')[0];
    const sectionTitle = firstLine.replace(/^#+\s*/, '').trim();
    return `<div class="proposal-section-block" id="psec-${idx}">
      <div class="section-regen-bar">
        <button class="section-regen-btn" data-idx="${idx}" data-title="${escHtml(sectionTitle)}" onclick="openSectionRegenModal(this)">&#x1F504; 재생성</button>
      </div>
      <div class="section-content">${renderMarkdown(section.trimStart())}</div>
    </div>`;
  }).join('');
}

function renderActiveProposalTab() {
  const tab = state.proposalTabs.find(t => t.id === state.activeProposalTabId);
  if (!tab) return;
  document.getElementById('proposalOutput').innerHTML = renderProposalWithSections(tab.content);
  const bo = document.getElementById('proposalBasedOn');
  bo.textContent = tab.basedOn?.filter(Boolean).length ? '참고 제안서: ' + tab.basedOn.filter(Boolean).join(', ') : '';
}

function switchProposalTab(id) {
  state.activeProposalTabId = id;
  const tab = state.proposalTabs.find(t => t.id === id);
  if (tab) state.proposalRaw = tab.content;
  renderProposalTabs();
  renderActiveProposalTab();
}

function closeProposalTab(id) {
  const idx = state.proposalTabs.findIndex(t => t.id === id);
  if (idx === -1) return;
  state.proposalTabs.splice(idx, 1);
  if (state.activeProposalTabId === id) {
    if (state.proposalTabs.length > 0) {
      const newTab = state.proposalTabs[Math.max(0, idx - 1)];
      state.activeProposalTabId = newTab.id;
      state.proposalRaw = newTab.content;
    } else {
      state.activeProposalTabId = null;
      state.proposalRaw = '';
      document.getElementById('proposalResult').style.display = 'none';
      saveProposalTabs();
      return;
    }
  }
  saveProposalTabs();
  renderProposalTabs();
  renderActiveProposalTab();
}

function saveProposalTabs() {
  try {
    const tabs = state.proposalTabs.slice(-10).map(t => ({ ...t, content: t.content.slice(0, 30000) }));
    localStorage.setItem('ai_proposal_tabs', JSON.stringify(tabs));
    localStorage.setItem('ai_active_proposal_tab', String(state.activeProposalTabId || ''));
  } catch (e) { /* storage full */ }
}

function loadProposalTabs() {
  try {
    const saved = localStorage.getItem('ai_proposal_tabs');
    if (!saved) return;
    const tabs = JSON.parse(saved);
    if (!Array.isArray(tabs) || tabs.length === 0) return;
    const activeIdStr = localStorage.getItem('ai_active_proposal_tab');
    state.proposalTabs = tabs;
    const activeTab = tabs.find(t => String(t.id) === activeIdStr) || tabs[tabs.length - 1];
    state.activeProposalTabId = activeTab.id;
    state.proposalRaw = activeTab.content;
    document.getElementById('proposalResult').style.display = 'block';
    renderProposalTabs();
    renderActiveProposalTab();
  } catch (e) {
    state.proposalTabs = [];
  }
}

// ══════════════════════════════════════════════════════════
// 카탈로그 제안서 탭
// ══════════════════════════════════════════════════════════

let catalogSpaces = [];  // [{id, space_name, items:[{code,qty,product}]}]
let _catalogSpaceIdSeq = 0;

function initCatalogTab() {
  if (catalogSpaces.length === 0) addCatalogSpace();
  renderCatalogSpaces();
  loadCatalogProposals();
}

function addCatalogSpace() {
  _catalogSpaceIdSeq++;
  catalogSpaces.push({ id: _catalogSpaceIdSeq, space_name: '', items: [] });
  renderCatalogSpaces();
}

function removeCatalogSpace(id) {
  catalogSpaces = catalogSpaces.filter(s => s.id !== id);
  renderCatalogSpaces();
}

function updateSpaceName(id, value) {
  const sp = catalogSpaces.find(s => s.id === id);
  if (sp) sp.space_name = value;
}

function renderCatalogSpaces() {
  const container = document.getElementById('catalogSpaceList');
  if (!container) return;
  container.innerHTML = catalogSpaces.map(sp => `
    <div class="catalog-space-card" id="space-card-${sp.id}">
      <div class="catalog-space-header">
        <input type="text" class="catalog-space-name-input" placeholder="공간명 (예: 4F 회의실)"
               value="${sp.space_name}" oninput="updateSpaceName(${sp.id}, this.value)" />
        <button class="icon-btn danger-btn" onclick="removeCatalogSpace(${sp.id})" title="공간 삭제">✕</button>
      </div>
      <div class="catalog-item-list" id="items-${sp.id}">
        ${renderSpaceItems(sp)}
      </div>
      <div class="catalog-add-item-row">
        <div class="catalog-code-wrap">
          <input type="text" class="catalog-code-input" id="code-input-${sp.id}"
                 placeholder="제품 코드 입력 (예: DKAR12WH001)"
                 oninput="searchCatalogProduct(${sp.id}, this.value)"
                 onkeydown="if(event.key==='Enter') addItemFromInput(${sp.id})" />
          <div class="catalog-search-dropdown" id="dropdown-${sp.id}" style="display:none"></div>
        </div>
        <input type="number" class="catalog-qty-input" id="qty-input-${sp.id}" value="1" min="1" placeholder="수량" />
        <button class="primary-btn" onclick="addItemFromInput(${sp.id})">+ 추가</button>
      </div>
    </div>
  `).join('');
}

function renderSpaceItems(sp) {
  if (!sp.items.length) return '<div class="catalog-empty-items">제품을 추가하세요</div>';
  return sp.items.map((item, idx) => `
    <div class="catalog-item-row">
      <div class="catalog-item-thumb">
        <img src="/api/catalog/image/${item.code}" alt="${item.code}"
             onerror="this.style.display='none'" />
      </div>
      <div class="catalog-item-info">
        <div class="catalog-item-code">${item.code}</div>
        <div class="catalog-item-name">${item.product ? item.product.name : '-'}</div>
        ${item.product && item.product.size_full ? `<div class="catalog-item-size">${item.product.size_full}</div>` : ''}
      </div>
      <input type="number" class="catalog-qty-small" value="${item.qty}" min="1"
             onchange="updateItemQty(${sp.id}, ${idx}, this.value)" />
      <span class="catalog-item-unit">EA</span>
      <button class="icon-btn danger-btn" onclick="removeItem(${sp.id}, ${idx})" title="삭제">✕</button>
    </div>
  `).join('');
}

let _searchTimer = null;
async function searchCatalogProduct(spaceId, query) {
  const dropdown = document.getElementById(`dropdown-${spaceId}`);
  if (!query || query.length < 2) { dropdown.style.display = 'none'; return; }
  clearTimeout(_searchTimer);
  _searchTimer = setTimeout(async () => {
    try {
      const results = await apiFetch(`/catalog/search?q=${encodeURIComponent(query)}`);
      if (!results.length) { dropdown.style.display = 'none'; return; }
      dropdown.innerHTML = results.slice(0, 8).map(p => `
        <div class="catalog-dropdown-item" onclick="selectProductFromDropdown(${spaceId}, '${p.code}')">
          <div class="dropdown-thumb"><img src="/api/catalog/image/${p.code}" alt="" onerror="this.style.display='none'" /></div>
          <span class="dropdown-code">${p.code}</span>
          <span class="dropdown-name">${p.name}</span>
          ${p.size_label ? `<span class="dropdown-size">${p.size_label}mm</span>` : ''}
        </div>
      `).join('');
      dropdown.style.display = 'block';
    } catch (e) { dropdown.style.display = 'none'; }
  }, 300);
}

async function selectProductFromDropdown(spaceId, code) {
  const input = document.getElementById(`code-input-${spaceId}`);
  if (input) input.value = code;
  const dropdown = document.getElementById(`dropdown-${spaceId}`);
  if (dropdown) dropdown.style.display = 'none';
}

async function addItemFromInput(spaceId) {
  const codeInput = document.getElementById(`code-input-${spaceId}`);
  const qtyInput = document.getElementById(`qty-input-${spaceId}`);
  if (!codeInput) return;
  const code = codeInput.value.trim().toUpperCase();
  const qty = parseInt(qtyInput?.value || '1', 10) || 1;
  if (!code) { showToast('제품 코드를 입력하세요.', 'info'); return; }

  const sp = catalogSpaces.find(s => s.id === spaceId);
  if (!sp) return;

  // 중복 체크
  if (sp.items.find(it => it.code === code)) {
    showToast('이미 추가된 제품입니다.', 'info'); return;
  }

  // 제품 정보 조회
  let product = null;
  try {
    product = await apiFetch(`/catalog/product/${code}`);
  } catch (e) {
    showToast(`코드 ${code} 를 찾을 수 없습니다.`, 'error'); return;
  }

  sp.items.push({ code, qty, product });
  codeInput.value = '';
  if (qtyInput) qtyInput.value = '1';
  const dropdown = document.getElementById(`dropdown-${spaceId}`);
  if (dropdown) dropdown.style.display = 'none';
  renderCatalogSpaces();
}

function removeItem(spaceId, itemIdx) {
  const sp = catalogSpaces.find(s => s.id === spaceId);
  if (sp) { sp.items.splice(itemIdx, 1); renderCatalogSpaces(); }
}

function updateItemQty(spaceId, itemIdx, value) {
  const sp = catalogSpaces.find(s => s.id === spaceId);
  if (sp && sp.items[itemIdx]) sp.items[itemIdx].qty = parseInt(value, 10) || 1;
}

async function generateCatalogPptx() {
  const title = document.getElementById('catalogTitle')?.value.trim();
  const client = document.getElementById('catalogClient')?.value.trim() || '';
  const dateStr = document.getElementById('catalogDate')?.value.trim() || '';

  if (!title) { showToast('제안서 제목을 입력하세요.', 'info'); return; }

  const validSpaces = catalogSpaces
    .filter(sp => sp.items.length > 0)
    .map(sp => ({
      space_name: sp.space_name || '공간',
      items: sp.items.map(it => ({
          code: it.code,
          qty: it.qty,
          name: it.product?.name || '',
          size_full: it.product?.size_full || '',
        })),
    }));

  if (!validSpaces.length) { showToast('공간에 제품을 추가하세요.', 'info'); return; }

  const btn = document.getElementById('catalogPptxBtn');
  const saveBtn = document.getElementById('catalogSaveBtn');
  if (btn) { btn.disabled = true; btn.textContent = '생성 중...'; }
  if (saveBtn) saveBtn.style.display = 'none';

  try {
    const res = await fetch('/api/catalog/pptx', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${state.token}` },
      body: JSON.stringify({ project_title: title, client_name: client, date_str: dateStr, spaces: validSpaces }),
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'PPTX 생성 실패');
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const safeName = [title, client].filter(Boolean).join('_').replace(/[/\\]/g, '-').slice(0, 80);
    a.download = `${safeName}.pptx`;
    a.click();
    URL.revokeObjectURL(url);
    // 마지막 요청 저장 → 저장 버튼 활성화
    state.lastCatalogReq = { project_title: title, client_name: client, date_str: dateStr, spaces: validSpaces };
    if (saveBtn) saveBtn.style.display = '';
    showToast('PPTX가 생성되었습니다. 저장 버튼으로 목록에 저장할 수 있습니다.', 'success');
  } catch (e) {
    showToast('생성 실패: ' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = '&#x1F4CA; PPTX 생성'; }
  }
}

async function saveCatalogProposal() {
  if (!state.lastCatalogReq) return;
  const btn = document.getElementById('catalogSaveBtn');
  if (btn) { btn.disabled = true; btn.textContent = '저장 중...'; }
  try {
    await apiFetch('/catalog/proposals', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(state.lastCatalogReq),
    });
    showToast('제안서가 저장되었습니다.', 'success');
    if (btn) btn.style.display = 'none';
    state.lastCatalogReq = null;
    await loadCatalogProposals();
  } catch (e) {
    showToast('저장 실패: ' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = '&#x1F4BE; 저장'; }
  }
}

async function loadCatalogProposals() {
  try {
    const list = await apiFetch('/catalog/proposals');
    renderCatalogProposals(list);
  } catch (e) {
    console.error('loadCatalogProposals 실패:', e);
    renderCatalogProposals([]);
  }
}

function renderCatalogProposals(list) {
  const container = document.getElementById('catalogSavedProposalList');
  if (!container) return;
  if (!list || list.length === 0) {
    container.innerHTML = '<div class="empty-msg">저장된 제안서가 없습니다.</div>';
    return;
  }
  container.innerHTML = list.map(p => {
    const parts = [p.project_title, p.client_name, p.date_str].filter(Boolean);
    const label = escHtml(parts.join(' · '));
    const dt = p.created_at ? new Date(p.created_at).toLocaleDateString('ko-KR') : '';
    return `
      <div class="saved-proposal-row">
        <div class="saved-proposal-info">
          <span class="saved-proposal-title">${label}</span>
          <span class="saved-proposal-date">${dt}</span>
        </div>
        <div class="saved-proposal-actions">
          <button class="icon-btn" onclick="downloadSavedProposal(${p.id})" title="다운로드">&#x1F4E5;</button>
          <button class="icon-btn danger-btn" onclick="deleteSavedProposal(${p.id})" title="삭제">✕</button>
        </div>
      </div>`;
  }).join('');
}

async function downloadSavedProposal(id) {
  const a = document.createElement('a');
  a.href = `/api/catalog/proposals/${id}/download`;
  // Authorization 헤더가 필요하므로 fetch로 처리
  try {
    const res = await fetch(`/api/catalog/proposals/${id}/download`, {
      headers: { 'Authorization': `Bearer ${state.token}` },
    });
    if (!res.ok) throw new Error('다운로드 실패');
    const disposition = res.headers.get('Content-Disposition') || '';
    const nameMatch = disposition.match(/filename\*=UTF-8''(.+)/);
    const filename = nameMatch ? decodeURIComponent(nameMatch[1]) : 'catalog.pptx';
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename; a.click();
    URL.revokeObjectURL(url);
  } catch (e) {
    showToast('다운로드 실패: ' + e.message, 'error');
  }
}

async function deleteSavedProposal(id) {
  if (!confirm('저장된 제안서를 삭제하시겠습니까?')) return;
  try {
    await apiFetch(`/catalog/proposals/${id}`, { method: 'DELETE' });
    showToast('삭제되었습니다.', 'success');
    await loadCatalogProposals();
  } catch (e) {
    showToast('삭제 실패: ' + e.message, 'error');
  }
}

async function scanNasCatalog() {
  const btn = document.getElementById('scanNasBtn');
  if (btn) { btn.disabled = true; btn.textContent = '스캔 중...'; }
  try {
    const result = await apiFetch('/catalog/scan', { method: 'POST' });
    showToast(`스캔 완료: ${result.added}개 추가, ${result.updated}개 갱신 (총 ${result.total}개)`, 'success');
  } catch (e) {
    showToast('스캔 실패: ' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = '&#x1F504; NAS 스캔'; }
  }
}


// ══════════════════════════════════════════════════
//  통합 검색
// ══════════════════════════════════════════════════

let _searchDebounceTimer = null;
let _searchFilter = 'all';
let _lastSearchQuery = '';

function openSearch() {
  if (!state.selectedDept) {
    showToast('부서를 먼저 선택해 주세요.', 'info');
    return;
  }
  const modal = document.getElementById('searchModal');
  modal.style.display = 'flex';

  const input = document.getElementById('searchInput');
  input.value = '';
  _lastSearchQuery = '';
  _searchFilter = 'all';

  // 필터 탭 초기화
  document.querySelectorAll('.search-filter-tab').forEach(t =>
    t.classList.toggle('active', t.dataset.filter === 'all')
  );
  document.getElementById('searchFilterBar').style.display = 'none';
  document.getElementById('searchClearBtn').style.display = 'none';
  _renderSearchEmpty();

  // 모달 열린 직후 input focus
  requestAnimationFrame(() => input.focus());
}

function closeSearch() {
  document.getElementById('searchModal').style.display = 'none';
  clearTimeout(_searchDebounceTimer);
}

function onSearchOverlayClick(e) {
  if (e.target === document.getElementById('searchModal')) closeSearch();
}

function onSearchKeydown(e) {
  if (e.key === 'Escape') { closeSearch(); return; }
  if (e.key === 'Enter') { clearTimeout(_searchDebounceTimer); _execSearch(); }
}

function onSearchInput() {
  const val = document.getElementById('searchInput').value;
  document.getElementById('searchClearBtn').style.display = val ? 'inline-block' : 'none';
  clearTimeout(_searchDebounceTimer);
  if (!val.trim()) {
    document.getElementById('searchFilterBar').style.display = 'none';
    _renderSearchEmpty();
    return;
  }
  _searchDebounceTimer = setTimeout(_execSearch, 380);
}

function clearSearch() {
  document.getElementById('searchInput').value = '';
  document.getElementById('searchClearBtn').style.display = 'none';
  document.getElementById('searchFilterBar').style.display = 'none';
  _lastSearchQuery = '';
  _renderSearchEmpty();
  document.getElementById('searchInput').focus();
}

function setSearchFilter(filter) {
  _searchFilter = filter;
  document.querySelectorAll('.search-filter-tab').forEach(t =>
    t.classList.toggle('active', t.dataset.filter === filter)
  );
  if (_lastSearchQuery) _execSearch();
}

function _renderSearchEmpty() {
  document.getElementById('searchResults').innerHTML = `
    <div class="search-empty-state">
      <div class="search-empty-icon">&#x1F50D;</div>
      <div>문서, 채팅 이력, 저장된 제안서를 통합 검색합니다</div>
      <div class="search-hint">팁: <kbd>Ctrl</kbd>+<kbd>K</kbd> 단축키로 언제든 검색</div>
    </div>`;
}

async function _execSearch() {
  const q = document.getElementById('searchInput').value.trim();
  if (!q || !state.selectedDept) return;
  _lastSearchQuery = q;

  document.getElementById('searchFilterBar').style.display = 'flex';
  document.getElementById('searchResults').innerHTML =
    `<div class="search-loading"><span class="search-loading-dots"></span> 검색 중...</div>`;

  try {
    const data = await apiFetch(
      `/search/?q=${encodeURIComponent(q)}&department_id=${state.selectedDept.id}&type=${_searchFilter}`
    );
    _renderSearchResults(data, q);
  } catch (e) {
    document.getElementById('searchResults').innerHTML =
      `<div class="search-no-results">&#x26A0; 검색 오류: ${escHtml(e.message)}</div>`;
  }
}

function _renderSearchResults(data, q) {
  const { results, total } = data;
  const el = document.getElementById('searchResults');

  if (total === 0) {
    el.innerHTML = `
      <div class="search-no-results">
        <div style="font-size:28px;margin-bottom:10px">&#x1F9D0;</div>
        <strong>${escHtml(q)}</strong>에 대한 검색 결과가 없습니다.
      </div>`;
    return;
  }

  const docTypeLabels = { manual: '메뉴얼', proposal: '제안서 참고', template: '양식', other: '기타' };
  const fileIcons = {
    pdf: '&#x1F4D5;', docx: '&#x1F4C4;', doc: '&#x1F4C4;',
    xlsx: '&#x1F4CA;', xls: '&#x1F4CA;', txt: '&#x1F4C3;',
    md: '&#x1F4C3;', csv: '&#x1F4CA;', pptx: '&#x1F4CA;', ppt: '&#x1F4CA;',
  };

  let html = '';

  // ── 문서 결과 ─────────────────────────────────
  if (results.docs.length > 0) {
    html += `
      <div class="search-group-header">
        <span>&#x1F4C4; 문서</span>
        <span class="search-group-count">${results.docs.length}</span>
      </div>`;
    results.docs.forEach(d => {
      const icon = fileIcons[d.file_type] || '&#x1F4C4;';
      const typeLabel = docTypeLabels[d.doc_type] || d.doc_type;
      html += `
        <div class="search-result-item" onclick="goToSearchResult('doc', ${d.id})">
          <div class="search-result-icon">${icon}</div>
          <div class="search-result-body">
            <div class="search-result-title">${_highlightKeyword(d.filename, q)}</div>
            <div class="search-result-snippet">${_highlightKeyword(d.snippet, q)}</div>
            <div class="search-result-meta">
              <span class="search-result-badge doc-type-${d.doc_type}">${typeLabel}</span>
              <span class="search-result-date">${formatDate(d.created_at)}</span>
              <span class="search-result-date">청크 ${d.chunk_count}개</span>
            </div>
          </div>
          <div class="search-result-arrow">&#x203A;</div>
        </div>`;
    });
    if (results.chats.length > 0 || results.proposals.length > 0) {
      html += `<div class="search-divider"></div>`;
    }
  }

  // ── 채팅 결과 ─────────────────────────────────
  if (results.chats.length > 0) {
    html += `
      <div class="search-group-header">
        <span>&#x1F4AC; 채팅</span>
        <span class="search-group-count">${results.chats.length}</span>
      </div>`;
    results.chats.forEach(c => {
      html += `
        <div class="search-result-item" onclick="goToSearchResult('chat', ${c.id}, ${c.session_id || 0})">
          <div class="search-result-icon">&#x1F4AC;</div>
          <div class="search-result-body">
            <div class="search-result-title">${_highlightKeyword(c.session_title, q)}</div>
            <div class="search-result-snippet">${_highlightKeyword(c.snippet, q)}</div>
            <div class="search-result-meta">
              <span class="search-result-badge chat">채팅</span>
              <span class="search-result-date">${formatDate(c.created_at)}</span>
            </div>
          </div>
          <div class="search-result-arrow">&#x203A;</div>
        </div>`;
    });
    if (results.proposals.length > 0) {
      html += `<div class="search-divider"></div>`;
    }
  }

  // ── 제안서 결과 ───────────────────────────────
  if (results.proposals.length > 0) {
    html += `
      <div class="search-group-header">
        <span>&#x1F4DD; 제안서</span>
        <span class="search-group-count">${results.proposals.length}</span>
      </div>`;
    results.proposals.forEach(p => {
      html += `
        <div class="search-result-item" onclick="goToSearchResult('proposal', ${p.id})">
          <div class="search-result-icon">&#x1F4DD;</div>
          <div class="search-result-body">
            <div class="search-result-title">${_highlightKeyword(p.title, q)}</div>
            <div class="search-result-snippet">${_highlightKeyword(p.snippet, q)}</div>
            <div class="search-result-meta">
              <span class="search-result-badge proposal">저장 제안서</span>
              <span class="search-result-date">${formatDate(p.created_at)}</span>
            </div>
          </div>
          <div class="search-result-arrow">&#x203A;</div>
        </div>`;
    });
  }

  el.innerHTML = html;
}

function _highlightKeyword(text, keyword) {
  if (!keyword || !text) return escHtml(text || '');
  try {
    const escaped = keyword.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const parts = String(text).split(new RegExp(`(${escaped})`, 'gi'));
    return parts.map((part, i) =>
      i % 2 === 1
        ? `<mark class="search-highlight">${escHtml(part)}</mark>`
        : escHtml(part)
    ).join('');
  } catch {
    return escHtml(text);
  }
}

async function goToSearchResult(type, id, sessionId) {
  closeSearch();

  if (type === 'doc') {
    // 문서 탭으로 이동 → renderDocList에서 state.highlightDocId를 감지해 스크롤+하이라이트
    state.highlightDocId = id;
    showTab('docs');

  } else if (type === 'chat') {
    showTab('chat');
    if (sessionId) {
      await loadSessions();
      selectSession(sessionId);
    }

  } else if (type === 'proposal') {
    showTab('proposal');
    // loadSavedProposals를 기다린 뒤 해당 제안서 열기
    await loadSavedProposals();
    selectSavedProposal(id);
  }
}

// ── 채팅 모드 ─────────────────────────────────────
async function loadChatModes() {
  const bar = document.getElementById('chatModeBar');
  if (!state.selectedDept) {
    if (bar) bar.style.display = 'none';
    return;
  }
  try {
    const modes = await apiFetch(`/chat/modes?department_id=${state.selectedDept.id}`);
    state.chatModes = modes;
    renderModePills();
  } catch (e) {
    state.chatModes = [];
    renderModePills();
  }
}

function renderModePills() {
  const bar = document.getElementById('chatModeBar');
  const pillList = document.getElementById('modePillList');
  const defaultPill = document.getElementById('modePillDefault');
  if (!bar || !pillList) return;

  // 모드가 없으면 바 숨김
  if (state.chatModes.length === 0) {
    bar.style.display = 'none';
    return;
  }
  bar.style.display = 'flex';

  // 기본 모드 pill 활성화 상태
  defaultPill.className = 'mode-pill' + (state.selectedModeId === null ? ' active' : '');

  // 모드 pills 렌더링
  pillList.innerHTML = state.chatModes.map(m => {
    const active = state.selectedModeId === m.id ? ' active' : '';
    const icon = m.icon || '🤖';
    return `<button class="mode-pill${active}" onclick="selectMode(${m.id})">${escHtml(icon)} ${escHtml(m.name)}</button>`;
  }).join('');
}

function selectMode(modeId) {
  state.selectedModeId = modeId;
  renderModePills();
  if (modeId === null) {
    showToast('기본 모드로 전환되었습니다.', 'info');
  } else {
    const mode = state.chatModes.find(m => m.id === modeId);
    if (mode) showToast(`"${mode.name}" 모드가 활성화되었습니다.`, 'info');
  }
}

// ── 채팅 모드 관리 모달 ──────────────────────────
function openModeModal() {
  renderChatModeList();
  cancelModeEdit();
  document.getElementById('chatModeModal').style.display = 'flex';
}

function closeChatModeModal(event) {
  if (event && event.target !== event.currentTarget) return;
  document.getElementById('chatModeModal').style.display = 'none';
}

function renderChatModeList() {
  const listEl = document.getElementById('chatModeList');
  if (!listEl) return;
  if (state.chatModes.length === 0) {
    listEl.innerHTML = '<p style="color:#94a3b8;font-size:13px;text-align:center;padding:12px 0">등록된 모드가 없습니다. 아래에서 새 모드를 추가하세요.</p>';
    return;
  }
  listEl.innerHTML = state.chatModes.map(m => `
    <div class="mode-item">
      <div class="mode-item-icon">${escHtml(m.icon || '🤖')}</div>
      <div class="mode-item-info">
        <div class="mode-item-name">${escHtml(m.name)}</div>
        ${m.description ? `<div class="mode-item-desc">${escHtml(m.description)}</div>` : ''}
      </div>
      <div class="mode-item-actions">
        <button class="mode-edit-btn" onclick="startModeEdit(${m.id})">수정</button>
        <button class="mode-delete-btn" onclick="deleteMode(${m.id})">삭제</button>
      </div>
    </div>
  `).join('');
}

function startModeEdit(modeId) {
  const m = state.chatModes.find(x => x.id === modeId);
  if (!m) return;
  document.getElementById('modeEditId').value = m.id;
  document.getElementById('modeFormTitle').textContent = '✏️ 모드 수정';
  document.getElementById('modeIcon').value = m.icon || '🤖';
  document.getElementById('modeName').value = m.name;
  document.getElementById('modeDescription').value = m.description || '';
  document.getElementById('modeInstructions').value = m.instructions;
  document.getElementById('modeSortOrder').value = m.sort_order ?? 0;
  document.getElementById('modeInstructions').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function cancelModeEdit() {
  document.getElementById('modeEditId').value = '';
  document.getElementById('modeFormTitle').textContent = '➕ 새 모드 추가';
  document.getElementById('modeIcon').value = '🤖';
  document.getElementById('modeName').value = '';
  document.getElementById('modeDescription').value = '';
  document.getElementById('modeInstructions').value = '';
  document.getElementById('modeSortOrder').value = '0';
}

async function saveModeForm() {
  if (!state.selectedDept) return;
  const editId = document.getElementById('modeEditId').value;
  const icon = document.getElementById('modeIcon').value.trim() || '🤖';
  const name = document.getElementById('modeName').value.trim();
  const description = document.getElementById('modeDescription').value.trim();
  const instructions = document.getElementById('modeInstructions').value.trim();
  const sort_order = parseInt(document.getElementById('modeSortOrder').value) || 0;

  if (!name) { showToast('모드 이름을 입력하세요.', 'error'); return; }
  if (!instructions) { showToast('AI 지시사항을 입력하세요.', 'error'); return; }

  try {
    if (editId) {
      await apiFetch(`/chat/modes/${editId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, description, instructions, icon, sort_order }),
      });
      showToast('모드가 수정되었습니다.', 'success');
    } else {
      await apiFetch('/chat/modes', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          department_id: state.selectedDept.id,
          name, description, instructions, icon, sort_order,
        }),
      });
      showToast('모드가 추가되었습니다.', 'success');
    }
    await loadChatModes();
    renderChatModeList();
    cancelModeEdit();
  } catch (e) {
    showToast('저장 실패: ' + e.message, 'error');
  }
}

async function deleteMode(modeId) {
  if (!confirm('이 모드를 삭제할까요?')) return;
  try {
    await apiFetch(`/chat/modes/${modeId}`, { method: 'DELETE' });
    if (state.selectedModeId === modeId) state.selectedModeId = null;
    await loadChatModes();
    renderChatModeList();
    showToast('모드가 삭제되었습니다.', 'success');
  } catch (e) {
    showToast('삭제 실패: ' + e.message, 'error');
  }
}

// ── 견적서 탭 ─────────────────────────────────────
const quoteState = {
  categories: [],
  selectedCategory: null,
  selectedSubcategory: null,
  sections: [],          // [{id, name, items:[{...quoteItem}]}]
  searchTimer: null,
  terms: {
    validity_days: 30,
    delivery_install: '포함',
    payment: '현금',
    delivery_period: '별도 협의',
    deposit: '30%',
  },
};

function initQuoteTab() {
  if (quoteState.sections.length === 0) addQuoteSection();
  loadQuoteCategories();
  loadQuoteSavedList();
  document.getElementById('quoteDate').value = new Date().toISOString().slice(0, 10);
}

async function scanQuotePriceList() {
  try {
    showToast('단가표 스캔 중...', 'info');
    const r = await apiFetch('/quote/scan', { method: 'POST' });
    if (r.warning) {
      showToast(`⚠️ ${r.warning}`, 'error');
    } else if (r.error) {
      showToast(`오류: ${r.error}`, 'error');
    } else if (r.total === 0) {
      showToast(`파일 ${r.files_found}개 발견했지만 품목 0개 — 서버 콘솔 로그를 확인해 주세요.`, 'error');
    } else {
      showToast(`스캔 완료 — 파일 ${r.files_found}개, 추가 ${r.added}개, 수정 ${r.updated}개, 전체 ${r.total}개`, 'success');
    }
    loadQuoteCategories();
  } catch (e) { showToast('스캔 실패: ' + e.message, 'error'); }
}

async function loadQuoteCategories() {
  try {
    quoteState.categories = await apiFetch('/quote/categories');
    renderQuoteCategoryTree();
  } catch (e) { console.error('카테고리 로드 실패', e); }
}

function renderQuoteCategoryTree() {
  const el = document.getElementById('quoteCategoryTree');
  if (!el) return;
  if (!quoteState.categories.length) {
    el.innerHTML = `<div style="padding:12px;font-size:12px;color:#94a3b8;text-align:center">
      <div style="margin-bottom:6px">단가표 DB가 비어 있습니다.</div>
      <div style="margin-bottom:8px">우측 섹션에서 직접 제품코드/제품명을 입력하거나,</div>
      <button onclick="scanQuotePriceList()" style="padding:4px 10px;border-radius:6px;background:var(--accent);color:#fff;border:none;cursor:pointer;font-size:12px">단가표 스캔</button>
    </div>`;
    return;
  }
  el.innerHTML = quoteState.categories.map(cat => {
    const isActive = quoteState.selectedCategory === cat.category;
    let html = `<div class="quote-cat-item${isActive ? ' active' : ''}" onclick="selectQuoteCategory('${escHtml(cat.category)}')">
      <span>&#x1F4C1; ${escHtml(cat.category)}</span>
      <span class="quote-cat-count">${cat.count}</span>
    </div>`;
    if (isActive && cat.subcategories.length) {
      html += cat.subcategories.map(sub =>
        `<div class="quote-subcat-item${quoteState.selectedSubcategory === sub ? ' active' : ''}" onclick="selectQuoteSubcategory('${escHtml(sub)}')">${escHtml(sub)}</div>`
      ).join('');
    }
    return html;
  }).join('');
}

async function selectQuoteCategory(cat) {
  quoteState.selectedCategory = cat;
  quoteState.selectedSubcategory = null;
  document.getElementById('quoteSearchInput').value = '';
  renderQuoteCategoryTree();
  await loadQuoteProducts();
}

async function selectQuoteSubcategory(sub) {
  quoteState.selectedSubcategory = sub;
  document.getElementById('quoteSearchInput').value = '';
  renderQuoteCategoryTree();
  await loadQuoteProducts();
}

function onQuoteSearch() {
  clearTimeout(quoteState.searchTimer);
  quoteState.searchTimer = setTimeout(loadQuoteProducts, 300);
}

async function loadQuoteProducts() {
  const q = document.getElementById('quoteSearchInput')?.value?.trim() || '';
  const cat = q ? '' : (quoteState.selectedCategory || '');
  const sub = q ? '' : (quoteState.selectedSubcategory || '');
  try {
    const items = await apiFetch(`/quote/items?q=${encodeURIComponent(q)}&category=${encodeURIComponent(cat)}&subcategory=${encodeURIComponent(sub)}&limit=60`);
    renderQuoteProductGrid(items);
  } catch (e) { console.error('제품 로드 실패', e); }
}

function renderQuoteProductGrid(items) {
  const el = document.getElementById('quoteProductGrid');
  if (!el) return;
  if (!items.length) {
    el.innerHTML = '<div style="padding:16px;text-align:center;color:#94a3b8;font-size:12px">제품이 없습니다</div>';
    return;
  }
  el.innerHTML = items.map(it => {
    const priceStr = it.list_price ? `${it.list_price.toLocaleString()}원` : (it.cost_price ? `원가 ${it.cost_price.toLocaleString()}원` : '단가 미등록');
    const hasImg = true; // always try
    const imgEl = `<img class="quote-product-thumb" src="/api/quote/image/${escHtml(it.code)}" onerror="this.style.display='none';this.nextElementSibling.style.display='flex'" loading="lazy" /><div class="quote-product-thumb-empty" style="display:none">&#x1F6CB;</div>`;
    return `<div class="quote-product-card" onclick="addQuoteItem(${JSON.stringify(it).replace(/"/g, '&quot;')})">
      ${imgEl}
      <div class="quote-product-info">
        <div class="quote-product-name">${escHtml(it.name)}</div>
        <div class="quote-product-spec">${escHtml(it.spec || it.code)}</div>
        <div class="quote-product-price">${priceStr}</div>
      </div>
      <button class="quote-add-btn" onclick="event.stopPropagation();addQuoteItem(${JSON.stringify(it).replace(/"/g, '&quot;')})">+</button>
    </div>`;
  }).join('');
}

// ── 섹션 관리 ─────────────────────────────────────
let _quoteSectionSeq = 0;

function addQuoteSection(name = '') {
  const id = ++_quoteSectionSeq;
  quoteState.sections.push({ id, name: name || `구역 ${id}`, items: [] });
  renderQuoteSections();
}

function removeQuoteSection(id) {
  quoteState.sections = quoteState.sections.filter(s => s.id !== id);
  renderQuoteSections();
  updateQuoteSummary();
}

function updateQuoteSectionName(id, name) {
  const s = quoteState.sections.find(s => s.id === id);
  if (s) s.name = name;
}

function addQuoteItem(item) {
  // 가장 마지막 섹션에 추가 (없으면 새 섹션 생성)
  if (!quoteState.sections.length) addQuoteSection();
  const section = quoteState.sections[quoteState.sections.length - 1];
  const existing = section.items.find(i => i.code === item.code);
  if (existing) {
    existing.qty += 1;
  } else {
    section.items.push({
      code: item.code,
      name: item.name,
      spec: item.spec || '',
      unit: item.unit || 'EA',
      qty: 1,
      cost_price: item.cost_price || 0,
      list_price: item.list_price || 0,
      install_rate: item.install_rate || 10,
      profit_rate: item.profit_rate || 20,
      prior_price: null,
      remark: '',
    });
  }
  renderQuoteSections();
  updateQuoteSummary();
  showToast(`"${item.name}" 추가됨`, 'info');
}

function removeQuoteItem(sectionId, code) {
  const s = quoteState.sections.find(s => s.id === sectionId);
  if (s) s.items = s.items.filter(i => i.code !== code);
  renderQuoteSections();
  updateQuoteSummary();
}

function updateQuoteItemField(sectionId, code, field, value) {
  const s = quoteState.sections.find(s => s.id === sectionId);
  if (!s) return;
  const item = s.items.find(i => i.code === code);
  if (!item) return;
  item[field] = field === 'qty' ? Math.max(1, parseInt(value) || 1) : field === 'unit' ? value : (parseFloat(value) || 0);
  renderQuoteSections();
  updateQuoteSummary();
}

function renderQuoteSections() {
  const el = document.getElementById('quoteSectionList');
  if (!el) return;
  if (!quoteState.sections.length) {
    el.innerHTML = '<div style="color:#94a3b8;font-size:13px;padding:8px 0;text-align:center">아래 [+ 구역 추가]를 눌러 시작하세요.</div>';
    return;
  }
  el.innerHTML = quoteState.sections.map(sec => {
    const itemRows = sec.items.map(it => {
      const unitPrice = _calcQuotePrice(it.cost_price, it.install_rate, it.profit_rate);
      const amount = unitPrice * it.qty;
      return `<tr>
        <td><img class="quote-item-thumb" src="/api/quote/image/${escHtml(it.code)}" onerror="this.style.display='none'" loading="lazy" /></td>
        <td>
          <div style="font-size:12px;font-weight:600">${escHtml(it.name || it.code)}</div>
          <div style="font-size:11px;color:#94a3b8">${escHtml(it.spec || '')}</div>
        </td>
        <td><select class="quote-item-num" onchange="updateQuoteItemField(${sec.id},'${escHtml(it.code)}','unit',this.value)" style="width:52px;padding:2px 4px">
          ${['EA','SET','개','식'].map(u => `<option${it.unit===u?' selected':''}>${u}</option>`).join('')}
        </select></td>
        <td><input class="quote-item-num" type="number" min="1" value="${it.qty}" onchange="updateQuoteItemField(${sec.id},'${escHtml(it.code)}','qty',this.value)" /></td>
        <td><input class="quote-item-num" type="number" min="0" value="${it.cost_price}" onchange="updateQuoteItemField(${sec.id},'${escHtml(it.code)}','cost_price',this.value)" style="width:80px" /></td>
        <td><input class="quote-item-num" type="number" min="0" max="100" value="${it.profit_rate}" onchange="updateQuoteItemField(${sec.id},'${escHtml(it.code)}','profit_rate',this.value)" style="width:52px" />%</td>
        <td style="text-align:right;font-weight:600;white-space:nowrap">${unitPrice.toLocaleString()}원</td>
        <td style="text-align:right;font-weight:600;white-space:nowrap;color:var(--accent)">${amount.toLocaleString()}원</td>
        <td><button class="quote-item-del" onclick="removeQuoteItem(${sec.id},'${escHtml(it.code)}')">&#x1F5D1;</button></td>
      </tr>`;
    }).join('');

    return `<div class="quote-section-card" id="qsec-${sec.id}">
      <div class="quote-section-header">
        <input type="text" value="${escHtml(sec.name)}" placeholder="구역명 (예: 워크스테이션)" onchange="updateQuoteSectionName(${sec.id},this.value)" />
        <button class="quote-section-remove" onclick="removeQuoteSection(${sec.id})" title="구역 삭제">&#x2715;</button>
      </div>
      ${sec.items.length ? `<table class="quote-item-table">
        <thead><tr><th>이미지</th><th>제품명</th><th>단위</th><th>수량</th><th>원가</th><th>이익율</th><th>단가</th><th>금액</th><th></th></tr></thead>
        <tbody>${itemRows}</tbody>
      </table>` : ''}
      <!-- 직접 입력 행 -->
      <div class="quote-add-row" id="qadd-${sec.id}">
        <input id="qcode-${sec.id}" type="text" placeholder="제품코드 입력 후 Enter" class="quote-add-code"
          onkeydown="if(event.key==='Enter')lookupAndAddQuoteItem(${sec.id})"
          oninput="onQuoteCodeInput(${sec.id}, this.value)" autocomplete="off" />
        <div class="quote-code-dropdown" id="qdrop-${sec.id}" style="display:none"></div>
        <input id="qname-${sec.id}" type="text" placeholder="제품명" class="quote-add-name" />
        <input id="qspec-${sec.id}" type="text" placeholder="규격" class="quote-add-spec" />
        <input id="qcost-${sec.id}" type="number" placeholder="원가" class="quote-item-num" style="width:80px" min="0" value="0" />
        <button class="quote-add-btn" onclick="manualAddQuoteItem(${sec.id})">&#x2B; 추가</button>
      </div>
    </div>`;
  }).join('');
}

function _calcQuotePrice(cost, installRate, profitRate) {
  const instF = (installRate || 0) / 100;
  const profF = (profitRate || 0) / 100;
  const effUnit = cost * (1 + instF);
  return profF < 1 ? Math.round(effUnit / (1 - profF)) : Math.round(effUnit);
}

// 코드 입력 → 서버 조회 후 필드 자동 채우기 + Enter로 추가
async function lookupAndAddQuoteItem(secId) {
  const codeEl = document.getElementById(`qcode-${secId}`);
  const code = codeEl?.value?.trim().toUpperCase();
  if (!code) return;
  try {
    const info = await apiFetch(`/quote/lookup/${encodeURIComponent(code)}`);
    document.getElementById(`qname-${secId}`).value = info.name || '';
    document.getElementById(`qspec-${secId}`).value = info.spec || '';
    document.getElementById(`qcost-${secId}`).value = info.cost_price || 0;
    // 잠깐 후 dropdown 닫고 추가
    const drop = document.getElementById(`qdrop-${secId}`);
    if (drop) drop.style.display = 'none';
    // 이름이 있으면 바로 추가, 없으면 커서를 이름 필드로
    if (info.name) {
      manualAddQuoteItem(secId);
    } else {
      document.getElementById(`qname-${secId}`)?.focus();
    }
  } catch (e) {
    showToast('조회 실패: ' + e.message, 'error');
  }
}

// 코드 입력 중 자동완성 드롭다운
let _quoteDropTimer = {};
function onQuoteCodeInput(secId, value) {
  const drop = document.getElementById(`qdrop-${secId}`);
  if (!drop) return;
  clearTimeout(_quoteDropTimer[secId]);
  if (!value || value.length < 1) { drop.style.display = 'none'; return; }
  _quoteDropTimer[secId] = setTimeout(async () => {
    try {
      const items = await apiFetch(`/quote/items?q=${encodeURIComponent(value)}&limit=10`);
      if (!items.length) { drop.style.display = 'none'; return; }
      drop.innerHTML = items.map(it => `
        <div class="quote-drop-item" onclick="selectQuoteDropItem(${secId}, '${escHtml(it.code)}', '${escHtml(it.name)}', '${escHtml(it.spec || '')}', ${it.cost_price || 0})">
          <span class="quote-drop-code">${escHtml(it.code)}</span>${escHtml(it.name)}
          ${it.spec ? `<span style="color:#94a3b8;margin-left:4px">${escHtml(it.spec)}</span>` : ''}
        </div>`).join('');
      drop.style.display = 'block';
    } catch { drop.style.display = 'none'; }
  }, 250);
}

// 드롭다운에서 항목 선택
function selectQuoteDropItem(secId, code, name, spec, cost) {
  const drop = document.getElementById(`qdrop-${secId}`);
  if (drop) drop.style.display = 'none';
  document.getElementById(`qcode-${secId}`).value = code;
  document.getElementById(`qname-${secId}`).value = name;
  document.getElementById(`qspec-${secId}`).value = spec;
  document.getElementById(`qcost-${secId}`).value = cost;
  manualAddQuoteItem(secId);
}

// 직접 입력 필드 값으로 품목 추가
function manualAddQuoteItem(secId) {
  const code = document.getElementById(`qcode-${secId}`)?.value?.trim().toUpperCase() || '';
  const name = document.getElementById(`qname-${secId}`)?.value?.trim() || '';
  const spec = document.getElementById(`qspec-${secId}`)?.value?.trim() || '';
  const cost = parseInt(document.getElementById(`qcost-${secId}`)?.value) || 0;
  if (!name && !code) { showToast('제품명 또는 코드를 입력해 주세요.', 'info'); return; }
  const sec = quoteState.sections.find(s => s.id === secId);
  if (!sec) return;
  const itemCode = code || `MANUAL-${Date.now()}`;
  const existing = sec.items.find(i => i.code === itemCode);
  if (existing) {
    existing.qty = (existing.qty || 1) + 1;
  } else {
    sec.items.push({ code: itemCode, name: name || code, spec, unit: 'EA', qty: 1, cost_price: cost, install_rate: 10, profit_rate: 20 });
  }
  // 입력 필드 초기화
  ['qcode','qname','qspec','qcost'].forEach(id => {
    const el = document.getElementById(`${id}-${secId}`);
    if (el) el.value = id === 'qcost' ? '0' : '';
  });
  const drop = document.getElementById(`qdrop-${secId}`);
  if (drop) drop.style.display = 'none';
  document.getElementById(`qcode-${secId}`)?.focus();
  renderQuoteSections();
  updateQuoteSummary();
  showToast(`"${name || code}" 추가됨`, 'info');
}

function updateQuoteSummary() {
  let total = 0;
  for (const sec of quoteState.sections) {
    for (const it of sec.items) {
      total += _calcQuotePrice(it.cost_price, it.install_rate, it.profit_rate) * it.qty;
    }
  }
  const vat = Math.round(total * 0.1);
  const grand = total + vat;
  const summaryEl = document.getElementById('quoteSummary');
  if (summaryEl) summaryEl.style.display = total > 0 ? 'block' : 'none';
  const fmt = v => v.toLocaleString() + '원';
  if (document.getElementById('quoteTotalAmount')) document.getElementById('quoteTotalAmount').textContent = fmt(total);
  if (document.getElementById('quoteVat')) document.getElementById('quoteVat').textContent = fmt(vat);
  if (document.getElementById('quoteGrandTotal')) document.getElementById('quoteGrandTotal').textContent = fmt(grand);
}

function setTerms(key, value) {
  quoteState.terms[key] = value;
  // 해당 그룹의 칩 active 토글
  const groupMap = {
    validity_days: 'termsValidity',
    delivery_install: 'termsDeliveryInstall',
    payment: 'termsPayment',
    delivery_period: 'termsDeliveryPeriod',
    deposit: 'termsDeposit',
  };
  const groupId = groupMap[key];
  if (!groupId) return;
  const chips = document.querySelectorAll(`#${groupId} .terms-chip`);
  chips.forEach(chip => {
    const chipVal = chip.textContent.trim();
    const match = key === 'validity_days' ? parseInt(chipVal) === value : chipVal === value;
    chip.classList.toggle('active', match);
  });
}

function _buildQuoteRequest() {
  const title  = document.getElementById('quoteTitle')?.value?.trim() || '';
  const client = document.getElementById('quoteClient')?.value?.trim() || '';
  const mgr    = document.getElementById('quoteManager')?.value?.trim() || '';
  const dt     = document.getElementById('quoteDate')?.value?.trim() || '';
  const items  = [];
  for (const sec of quoteState.sections) {
    for (const it of sec.items) {
      items.push({ section: sec.name, ...it });
    }
  }
  return { project_title: title, client_name: client, manager_name: mgr, date_str: dt, items, terms: quoteState.terms };
}

async function generateQuoteExcel() {
  const req = _buildQuoteRequest();
  if (!req.items.length) { showToast('품목을 추가해 주세요.', 'info'); return; }
  try {
    showToast('견적서 생성 중...', 'info');
    const resp = await fetch('/api/quote/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${state.token}` },
      body: JSON.stringify(req),
    });
    if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail || '오류'); }
    const blob = await resp.blob();
    const cd = resp.headers.get('content-disposition') || '';
    const match = cd.match(/filename\*?=(?:UTF-8'')?([^;]+)/i);
    const filename = match ? decodeURIComponent(match[1].replace(/"/g, '')) : '견적서.xlsx';
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename; a.click();
    URL.revokeObjectURL(url);
    showToast('견적서가 다운로드되었습니다.', 'success');
  } catch (e) { showToast('생성 실패: ' + e.message, 'error'); }
}

async function saveQuoteProposal() {
  const req = _buildQuoteRequest();
  if (!req.items.length) { showToast('품목을 추가해 주세요.', 'info'); return; }
  if (!req.project_title) { showToast('프로젝트명을 입력해 주세요.', 'info'); return; }
  try {
    await apiFetch('/quote/proposals', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(req),
    });
    showToast('견적서가 저장되었습니다.', 'success');
    loadQuoteSavedList();
  } catch (e) { showToast('저장 실패: ' + e.message, 'error'); }
}

async function loadQuoteSavedList() {
  try {
    const list = await apiFetch('/quote/proposals');
    const el = document.getElementById('quoteSavedList');
    if (!el) return;
    if (!list.length) { el.innerHTML = '<div style="color:#94a3b8;font-size:12px">저장된 견적서가 없습니다.</div>'; return; }
    el.innerHTML = list.map(p => `
      <div class="catalog-saved-item">
        <div class="catalog-saved-info">
          <div class="catalog-saved-title">${escHtml(p.project_title)}</div>
          <div class="catalog-saved-meta">${escHtml(p.client_name || '')} ${escHtml(p.date_str || '')} · ${formatDate(p.created_at)}</div>
        </div>
        <div style="display:flex;gap:6px">
          <a href="/api/quote/proposals/${p.id}/download" class="catalog-dl-btn" download>&#x2B07;</a>
          <button class="catalog-del-btn" onclick="deleteQuoteProposal(${p.id})">&#x1F5D1;</button>
        </div>
      </div>
    `).join('');
  } catch (e) { console.error('저장 목록 로드 실패', e); }
}

async function deleteQuoteProposal(id) {
  if (!confirm('이 견적서를 삭제할까요?')) return;
  try {
    await apiFetch(`/quote/proposals/${id}`, { method: 'DELETE' });
    showToast('삭제되었습니다.', 'success');
    loadQuoteSavedList();
  } catch (e) { showToast('삭제 실패: ' + e.message, 'error'); }
}

// ── 호텔 견적서 ──────────────────────────────────────────

const HQ_FB_ITEMS_DEFAULT = [
  { id: 'banquet',    label: '연회 반상 (우거지해장국/소불고기/비빔밥)', price: 30000,   note: '인원 입력' },
  { id: 'western_a',  label: '연회 양식 코스 A',       price: 99000,   note: '인원 입력' },
  { id: 'western_b',  label: '연회 양식 코스 B',       price: 120000,  note: '인원 입력' },
  { id: 'western_c',  label: '연회 양식 코스 C',       price: 140000,  note: '인원 입력' },
  { id: 'soft_drink', label: '소프트 드링크 (콜라/사이다)', price: 6000, note: '수량 입력' },
  { id: 'beer_soju',  label: '맥주/소주',              price: 6000,    note: '수량 입력' },
  { id: 'unlimited',  label: '주류 무제한 (인당/병맥주+소주)', price: 15500, note: '인원 입력' },
  { id: 'coffee_tea', label: '커피/티',                price: 7000,    note: '수량 입력' },
  { id: 'cb_a',       label: '커피브레이크 A (커피/티+쿠키+미니케익)', price: 16000, note: '인원 입력' },
  { id: 'cb_b',       label: '커피브레이크 B (커피/티+쿠키+미니케익+과일)', price: 23000, note: '인원 입력' },
  { id: 'snack_box',  label: '다과 반입비용 (박스과자·캔음료)', price: 100000, note: '박스 수 입력' },
  { id: 'water',      label: '생수',                   price: 1000,    note: '수량 입력' },
];

let _fbItemsOverride  = null;  // 수정 모드에서 저장된 F&B 항목으로 대체
let _editingSaveId    = null;  // 수정 중인 save_id (null이면 신규 저장)
let _hqFbItemsCache   = null;  // 서버에서 불러온 F&B 항목 캐시

function getHqFbItems() {
  if (_fbItemsOverride !== null) return _fbItemsOverride;
  if (_hqFbItemsCache !== null && _hqFbItemsCache.length > 0) return _hqFbItemsCache;
  return HQ_FB_ITEMS_DEFAULT;
}

async function loadHqFbItems() {
  try {
    const items = await apiFetch('/hotel-quote/fb-items');
    if (Array.isArray(items) && items.length > 0) {
      _hqFbItemsCache = items.map((it, i) => ({
        id: `srv_${i}`, label: it.label, price: it.price || 0, note: it.note || '수량 입력'
      }));
    } else {
      _hqFbItemsCache = null;  // 서버에 없으면 기본값 사용
    }
  } catch(e) {
    _hqFbItemsCache = null;
  }
  initHqFbTbody();
}

function initHotelQuoteTab() {
  // ── 타임 피커 초기화 ──
  const tsH = document.getElementById('hq_ts_h');
  const teH = document.getElementById('hq_te_h');
  if (tsH && !tsH.dataset.init) {
    tsH.dataset.init = '1';
    for (let h = 0; h < 24; h++) {
      const o = document.createElement('option');
      o.value = h; o.textContent = String(h).padStart(2,'0');
      tsH.appendChild(o);
    }
    tsH.value = 9;
  }
  if (teH && !teH.dataset.init) {
    teH.dataset.init = '1';
    for (let h = 0; h < 24; h++) {
      const o = document.createElement('option');
      o.value = h; o.textContent = String(h).padStart(2,'0');
      teH.appendChild(o);
    }
    teH.value = 18;
  }
  const MINS = ['10','20','30','40','50','00'];
  ['hq_ts_m_wrap','hq_te_m_wrap'].forEach((wrapId, wi) => {
    const wrap = document.getElementById(wrapId);
    if (!wrap || wrap.dataset.init) return;
    wrap.dataset.init = '1';
    const prefix = wi === 0 ? 'hq_tsm' : 'hq_tem';
    const defaultMin = wi === 0 ? '00' : '00';
    MINS.forEach(m => {
      const btn = document.createElement('button');
      btn.type = 'button'; btn.id = `${prefix}_${m}`;
      btn.textContent = m;
      btn.dataset.min = m;
      btn.style.cssText = 'padding:3px 7px;border:1px solid var(--border);border-radius:4px;font-size:12px;cursor:pointer;background:var(--surface);color:var(--text)';
      if (m === defaultMin) { btn.style.background = 'var(--accent,#38bdf8)'; btn.style.color = '#fff'; }
      btn.onclick = () => {
        wrap.querySelectorAll('button').forEach(b => { b.style.background = 'var(--surface)'; b.style.color = 'var(--text)'; });
        btn.style.background = 'var(--accent,#38bdf8)'; btn.style.color = '#fff';
        updateHqTime();
      };
      wrap.appendChild(btn);
    });
  });
  updateHqTime();

  // ── F&B tbody 초기화 (서버에서 항목 로드) ──
  loadHqFbItems();
}

function initHqFbTbody() {
  const tbody = document.getElementById('hq_fb_tbody');
  if (!tbody) return;
  tbody.innerHTML = getHqFbItems().map(item => {
    const priceLabel = item.price ? item.price.toLocaleString() + '원' : '직접 입력';
    return `<tr>
      <td style="padding:7px 10px;border-bottom:1px solid var(--border)">${escHtml(item.label)}</td>
      <td style="padding:7px 10px;border-bottom:1px solid var(--border);text-align:right;font-size:12px;color:var(--text-secondary)">${priceLabel}</td>
      <td style="padding:7px 10px;border-bottom:1px solid var(--border);text-align:center">
        <input type="number" id="hq_fb_${item.id}" min="0" value="0"
          style="width:90px;padding:4px 6px;border:1px solid var(--border);border-radius:4px;font-size:12px;text-align:center"
          oninput="calcHotelQuote()" />
      </td>
      <td style="padding:7px 10px;border-bottom:1px solid var(--border);text-align:right;font-weight:600" id="hq_fb_amt_${item.id}">-</td>
    </tr>`;
  }).join('');
  calcHotelQuote();
}

function buildHqDate() {
  const y = document.getElementById('hq_date_y')?.value || '';
  const m = document.getElementById('hq_date_m')?.value || '';
  const d = document.getElementById('hq_date_d')?.value || '';
  const hqDate = document.getElementById('hq_date');
  if (!hqDate) return;
  if (y && m && d) {
    const dateStr = `${String(y).padStart(4,'0')}-${String(m).padStart(2,'0')}-${String(d).padStart(2,'0')}`;
    hqDate.value = dateStr;
    const entered = new Date(dateStr);
    const today = new Date(); today.setHours(0, 0, 0, 0);
    if (entered < today) {
      if (!confirm('입력하신 날짜가 오늘보다 이전입니다.\n지난 날짜로 계속 진행하시겠습니까?')) {
        const dEl = document.getElementById('hq_date_d');
        if (dEl) dEl.value = '';
        hqDate.value = '';
      }
    }
  } else {
    hqDate.value = '';
  }
}

function onHqDateYInput() {
  const el = document.getElementById('hq_date_y');
  if (!el) return;
  if (el.value.length > 4) el.value = el.value.slice(0, 4);
  if (el.value.length >= 4) document.getElementById('hq_date_m')?.focus();
  buildHqDate();
}

function onHqDateMInput() {
  const el = document.getElementById('hq_date_m');
  if (!el) return;
  let v = parseInt(el.value);
  if (v > 12) { el.value = '12'; v = 12; }
  if (el.value.length > 2) el.value = el.value.slice(0, 2);
  // 2~9: 한 자리면 완전한 월, 1은 10/11/12 가능하므로 대기
  if ((v >= 2 && v <= 9 && el.value.length === 1) || el.value.length >= 2) {
    document.getElementById('hq_date_d')?.focus();
  }
  buildHqDate();
}

function updateHqTime() {
  const manual = document.getElementById('hq_time_manual_toggle')?.checked;
  if (manual) return;

  const tsH = parseInt(document.getElementById('hq_ts_h')?.value) || 0;
  const teH = parseInt(document.getElementById('hq_te_h')?.value) || 0;
  const tsWrap = document.getElementById('hq_ts_m_wrap');
  const teWrap = document.getElementById('hq_te_m_wrap');
  const tsM = parseInt(tsWrap?.querySelector('button[style*="var(--accent"]')?.dataset.min ?? '0');
  const teM = parseInt(teWrap?.querySelector('button[style*="var(--accent"]')?.dataset.min ?? '0');

  const fmt2 = n => String(n).padStart(2,'0');
  const timeStr = `${fmt2(tsH)}:${fmt2(tsM)} ~ ${fmt2(teH)}:${fmt2(teM)}`;
  const hqTime = document.getElementById('hq_time');
  if (hqTime) hqTime.value = timeStr;

  // 이용시간 자동계산: 30분 이하 버림, 31분 이상 올림 (최소 1시간)
  const diffMin = (teH * 60 + teM) - (tsH * 60 + tsM);
  if (diffMin > 0) {
    const rem = diffMin % 60;
    const hours = Math.max(1, rem <= 30 ? Math.floor(diffMin / 60) : Math.ceil(diffMin / 60));
    const vh = document.getElementById('hq_venue_hours');
    if (vh) { vh.value = hours; vh.readOnly = true; vh.style.opacity = '0.65'; vh.title = '행사시간에서 자동계산됨'; }
    calcHotelQuote();
  }
}

function toggleHqTimeManual() {
  const checked = document.getElementById('hq_time_manual_toggle')?.checked;
  const pickerWrap = document.getElementById('hq_time_picker_wrap');
  const manualInput = document.getElementById('hq_time');
  const vh = document.getElementById('hq_venue_hours');
  if (checked) {
    if (pickerWrap) pickerWrap.style.display = 'none';
    if (manualInput) { manualInput.style.display = 'block'; if (!manualInput.value) manualInput.focus(); }
    // 수동모드: 이용시간 직접 입력 가능
    if (vh) { vh.readOnly = false; vh.style.opacity = ''; vh.title = ''; }
  } else {
    if (pickerWrap) pickerWrap.style.display = 'flex';
    if (manualInput) manualInput.style.display = 'none';
    updateHqTime();
  }
}

// "HH:MM ~ HH:MM" 형식의 시간 문자열을 파싱해 피커에 복원. 성공 시 true 반환.
function _tryRestoreTimePicker(timeStr) {
  if (!timeStr) return false;
  const m = timeStr.match(/^(\d{1,2}):(\d{2})\s*~\s*(\d{1,2}):(\d{2})$/);
  if (!m) return false;
  const [, sh, sm, eh, em] = m;
  const tsH = document.getElementById('hq_ts_h');
  const teH = document.getElementById('hq_te_h');
  if (!tsH || !teH) return false;
  tsH.value = parseInt(sh);
  teH.value = parseInt(eh);
  ['hq_ts_m_wrap', 'hq_te_m_wrap'].forEach((id, idx) => {
    const targetMin = parseInt(idx === 0 ? sm : em);
    const wrap = document.getElementById(id);
    if (!wrap) return;
    wrap.querySelectorAll('button').forEach(b => {
      const active = parseInt(b.dataset.min) === targetMin;
      b.style.background = active ? 'var(--accent,#38bdf8)' : 'var(--surface)';
      b.style.color      = active ? '#fff' : 'var(--text)';
    });
  });
  return true;
}

function setHqEmailDomain(domain) {
  const domIds = ['hq_dom_naver','hq_dom_gmail','hq_dom_daum','hq_dom_custom'];
  const domMap = { 'naver.com':'hq_dom_naver', 'gmail.com':'hq_dom_gmail', 'daum.net':'hq_dom_daum', 'custom':'hq_dom_custom' };
  domIds.forEach(id => {
    const btn = document.getElementById(id);
    if (!btn) return;
    btn.style.background = 'var(--surface)'; btn.style.color = 'var(--text)';
    btn.style.borderColor = 'var(--border)'; btn.style.fontWeight = 'normal';
  });
  const activeBtn = document.getElementById(domMap[domain]);
  if (activeBtn) { activeBtn.style.background = 'var(--accent,#38bdf8)'; activeBtn.style.color = '#fff'; activeBtn.style.borderColor = 'var(--accent,#38bdf8)'; activeBtn.style.fontWeight = '600'; }

  const customInput = document.getElementById('hq_email_domain_custom');
  const domainText  = document.getElementById('hq_email_domain_text');
  if (domain === 'custom') {
    if (customInput) { customInput.style.display = 'block'; customInput.value = ''; customInput.focus(); }
    if (domainText)  domainText.textContent = '';
  } else {
    if (customInput) { customInput.style.display = 'none'; customInput.value = ''; }
    if (domainText)  domainText.textContent = domain;
  }
  buildHqEmail();
}

function buildHqEmail() {
  const id = document.getElementById('hq_email_id')?.value.trim() || '';
  const customInput = document.getElementById('hq_email_domain_custom');
  const domainText  = document.getElementById('hq_email_domain_text')?.textContent || '';
  const domain = customInput?.style.display !== 'none'
    ? (customInput?.value.trim() || '')
    : domainText;
  const hqEmail = document.getElementById('hq_email');
  if (hqEmail) hqEmail.value = (id && domain) ? `${id}@${domain}` : '';
}

const HQ_ROOMS = {
  conf7:  { label: '7층 컨퍼런스7 (대관료)',  price: 330000, remark: '빔&스크린 / 노트북 준비 필수 · 유선1·무선2', av: '빔프로젝터&스크린' },
  conf16: { label: '16층 컨퍼런스16 (대관료)', price: 550000, remark: '빔&스크린 / 노트북 준비 필수 · 유선2·무선2', av: '빔프로젝터&스크린' },
  glass:  { label: '7층 글라스룸2 (대관료)',   price: 110000, remark: 'TV 연결 가능 · 마이크 없음',                av: 'TV (무료)' },
};

function onHotelRoomChange() {
  const roomType = document.querySelector('input[name="hq_room"]:checked')?.value || 'conf7';
  const room = HQ_ROOMS[roomType];
  const labelEl  = document.getElementById('hq_room_label');
  const priceEl  = document.getElementById('hq_room_price');
  const remarkEl = document.getElementById('hq_room_remark');
  const avEl     = document.getElementById('hq_av_label');
  if (labelEl)  labelEl.textContent  = room.label;
  if (priceEl)  priceEl.textContent  = room.price.toLocaleString() + '원';
  if (remarkEl) remarkEl.textContent = room.remark;
  if (avEl)     avEl.textContent     = room.av;

  // 글라스룸: 음향·현수막 사용 불가 → 해당 행 숨김
  const isGlass = roomType === 'glass';
  ['hq_sound_row','hq_banner_row'].forEach(id => {
    const row = document.getElementById(id);
    if (row) row.style.display = isGlass ? 'none' : '';
  });
  if (isGlass) {
    const bq = document.getElementById('hq_banner_qty');
    if (bq) bq.value = '0';
  }
  calcHotelQuote();
}

function onHqDiscountPctChange() {
  calcHotelQuote();
}

function calcHotelQuote() {
  const fmt = n => n > 0 ? n.toLocaleString() + '원' : '-';

  // Section A
  const roomType = document.querySelector('input[name="hq_room"]:checked')?.value || 'conf7';
  const roomPrice = HQ_ROOMS[roomType]?.price || 330000;
  const venueHours = parseInt(document.getElementById('hq_venue_hours')?.value) || 1;
  const bannerQty  = parseInt(document.getElementById('hq_banner_qty')?.value) || 0;

  const venueAmt  = roomPrice * venueHours;
  const bannerAmt = 110000 * bannerQty;
  const rawSubA   = venueAmt + bannerAmt;

  const pct        = parseFloat(document.getElementById('hq_discount_pct')?.value) || 0;
  const pctAmt     = pct > 0 ? Math.round(rawSubA * pct / 100) : 0;
  const extraAmt   = parseInt(document.getElementById('hq_discount_extra')?.value) || 0;
  const totalDisc  = Math.min(pctAmt + extraAmt, rawSubA);
  const subA       = rawSubA - totalDisc;

  // 할인 표시 업데이트
  const pctDispEl  = document.getElementById('hq_pct_amount_display');
  const discTotalEl= document.getElementById('hq_discount_total');
  const hintEl     = document.getElementById('hq_discount_hint');
  if (pctDispEl)   pctDispEl.textContent  = pctAmt > 0 ? `(-${pctAmt.toLocaleString()}원)` : '';
  if (discTotalEl) {
    if (totalDisc > 0) {
      const parts = [];
      if (pctAmt > 0) parts.push(`${pct}%: -${pctAmt.toLocaleString()}원`);
      if (extraAmt > 0) parts.push(`추가: -${extraAmt.toLocaleString()}원`);
      discTotalEl.textContent = `-${totalDisc.toLocaleString()}원`;
      if (hintEl) hintEl.textContent = parts.join(' + ');
    } else {
      discTotalEl.textContent = '-';
      if (hintEl) hintEl.textContent = '';
    }
  }

  const venueEl  = document.getElementById('hq_venue_amt');
  const bannerEl = document.getElementById('hq_banner_amt');
  const subAEl   = document.getElementById('hq_sub_a');
  if (venueEl)  venueEl.textContent  = fmt(venueAmt);
  if (bannerEl) bannerEl.textContent = bannerQty > 0 ? fmt(bannerAmt) : '-';
  if (subAEl)   subAEl.textContent   = totalDisc > 0 ? `${subA.toLocaleString()}원` : fmt(rawSubA);

  // Section B
  let subB = 0;
  getHqFbItems().forEach(item => {
    const val = parseInt(document.getElementById(`hq_fb_${item.id}`)?.value) || 0;
    const amt = item.price ? item.price * val : val;
    const amtEl = document.getElementById(`hq_fb_amt_${item.id}`);
    if (amtEl) amtEl.textContent = amt > 0 ? fmt(amt) : '-';
    subB += amt;
  });
  const subBEl = document.getElementById('hq_sub_b');
  if (subBEl) subBEl.textContent = fmt(subB);

  // Grand Total
  const grandEl = document.getElementById('hq_grand_total');
  const grand = subA + subB;
  if (grandEl) grandEl.textContent = grand > 0 ? grand.toLocaleString() + '원' : '-';
}

function resetHotelQuote() {
  ['hq_event_name','hq_organizer','hq_tel','hq_approved_by'].forEach(id => {
    const el = document.getElementById(id); if (el) el.value = '';
  });
  ['hq_date_y','hq_date_m','hq_date_d','hq_date'].forEach(id => {
    const el = document.getElementById(id); if (el) el.value = '';
  });
  const gEl = document.getElementById('hq_guaranteed'); if (gEl) gEl.value = '1';
  const vhEl = document.getElementById('hq_venue_hours'); if (vhEl) vhEl.value = '1';
  const conf7Radio = document.querySelector('input[name="hq_room"][value="conf7"]');
  if (conf7Radio) { conf7Radio.checked = true; onHotelRoomChange(); }

  // 타임피커 리셋
  const manualToggle = document.getElementById('hq_time_manual_toggle');
  if (manualToggle) manualToggle.checked = false;
  const tsH = document.getElementById('hq_ts_h'); if (tsH) tsH.value = 9;
  const teH = document.getElementById('hq_te_h'); if (teH) teH.value = 18;
  ['hq_ts_m_wrap','hq_te_m_wrap'].forEach(id => {
    const wrap = document.getElementById(id); if (!wrap) return;
    wrap.querySelectorAll('button').forEach(b => { b.style.background = 'var(--surface)'; b.style.color = 'var(--text)'; });
    const first = wrap.querySelector('button[data-min="00"]');
    if (first) { first.style.background = 'var(--accent,#38bdf8)'; first.style.color = '#fff'; }
  });
  toggleHqTimeManual();

  // 이메일 리셋
  const emailId = document.getElementById('hq_email_id'); if (emailId) emailId.value = '';
  const emailCustom = document.getElementById('hq_email_domain_custom'); if (emailCustom) { emailCustom.style.display = 'none'; emailCustom.value = ''; }
  const domText = document.getElementById('hq_email_domain_text'); if (domText) domText.textContent = '선택하세요';
  const emailHidden = document.getElementById('hq_email'); if (emailHidden) emailHidden.value = '';
  ['hq_dom_naver','hq_dom_gmail','hq_dom_daum','hq_dom_custom'].forEach(id => {
    const btn = document.getElementById(id); if (!btn) return;
    btn.style.background = 'var(--surface)'; btn.style.color = 'var(--text)'; btn.style.borderColor = 'var(--border)'; btn.style.fontWeight = 'normal';
  });

  const discPct   = document.getElementById('hq_discount_pct');   if (discPct)   discPct.value   = '0';
  const discExtra = document.getElementById('hq_discount_extra'); if (discExtra) discExtra.value = '0';
  const discPctEl = document.getElementById('hq_pct_amount_display'); if (discPctEl) discPctEl.textContent = '';
  const discTotal = document.getElementById('hq_discount_total'); if (discTotal) discTotal.textContent = '-';
  const discHint  = document.getElementById('hq_discount_hint');  if (discHint)  discHint.textContent  = '';

  getHqFbItems().forEach(item => {
    const el = document.getElementById(`hq_fb_${item.id}`); if (el) el.value = '0';
  });
  calcHotelQuote();
}

async function downloadHotelQuote() {
  const event_name   = document.getElementById('hq_event_name')?.value.trim() || '';
  const organizer    = document.getElementById('hq_organizer')?.value.trim() || '';
  const date_str     = document.getElementById('hq_date')?.value || '';
  const time_str     = document.getElementById('hq_time')?.value.trim() || '';
  const guaranteed   = parseInt(document.getElementById('hq_guaranteed')?.value) || 0;
  const expected     = parseInt(document.getElementById('hq_expected')?.value) || null;
  const telephone    = document.getElementById('hq_tel')?.value.trim() || '';
  buildHqEmail();
  const email        = document.getElementById('hq_email')?.value.trim() || '';
  const approved_by  = document.getElementById('hq_approved_by')?.value.trim() || '';
  const room_type    = document.querySelector('input[name="hq_room"]:checked')?.value || 'conf7';
  const venue_hours  = parseInt(document.getElementById('hq_venue_hours')?.value) || 1;
  const banner_qty   = parseInt(document.getElementById('hq_banner_qty')?.value) || 0;

  if (!event_name)  { showToast('행사명을 입력해주세요.', 'info'); return; }
  if (!date_str)    { showToast('행사일자를 선택해주세요.', 'info'); return; }
  if (!guaranteed)  { showToast('확정인원을 입력해주세요.', 'info'); return; }
  if (!approved_by) { showToast('담당자를 선택해주세요.', 'warning'); document.getElementById('hq_approved_by')?.focus(); return; }

  const discount_pct   = parseFloat(document.getElementById('hq_discount_pct')?.value)   || 0;
  const discount_extra = parseInt(document.getElementById('hq_discount_extra')?.value) || 0;
  const fb_custom = getHqFbItems().map(item => ({
    label: item.label,
    price: item.price || 0,
    qty:   parseInt(document.getElementById(`hq_fb_${item.id}`)?.value) || 0,
  }));

  const body = {
    event_name, organizer, date_str, time_str,
    guaranteed_no: guaranteed,
    telephone, email, approved_by,
    room_type, venue_hours, banner_qty,
    discount_pct, discount_extra,
    fb_custom,
  };

  const btn = document.getElementById('hotelDownloadBtn');
  if (btn) { btn.disabled = true; btn.textContent = '생성 중...'; }
  try {
    const resp = await fetch(`${API}/hotel-quote/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${state.token}` },
      body: JSON.stringify(body),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || '견적서 생성 실패');
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const venueLabel = (HQ_ROOMS[room_type]?.label || room_type).split(' (')[0];
    a.download = `${date_str}_${event_name}_${venueLabel}.xlsx`;
    a.click();
    URL.revokeObjectURL(url);
    showToast('견적서가 다운로드되었습니다.', 'success');
  } catch (e) {
    showToast(e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '📥 견적서 다운로드'; }
  }
}

async function saveHotelQuote() {
  const event_name  = document.getElementById('hq_event_name')?.value.trim() || '';
  const organizer   = document.getElementById('hq_organizer')?.value.trim() || '';
  const date_str    = document.getElementById('hq_date')?.value || '';
  const time_str    = document.getElementById('hq_time')?.value.trim() || '';
  const guaranteed  = parseInt(document.getElementById('hq_guaranteed')?.value) || 0;
  const telephone   = document.getElementById('hq_tel')?.value.trim() || '';
  buildHqEmail();
  const email       = document.getElementById('hq_email')?.value.trim() || '';
  const approved_by = document.getElementById('hq_approved_by')?.value.trim() || '';
  const room_type   = document.querySelector('input[name="hq_room"]:checked')?.value || 'conf7';
  const venue_hours = parseInt(document.getElementById('hq_venue_hours')?.value) || 1;
  const banner_qty  = parseInt(document.getElementById('hq_banner_qty')?.value) || 0;

  if (!event_name) { showToast('행사명을 입력해주세요.', 'info'); return; }
  if (!date_str)   { showToast('행사일자를 선택해주세요.', 'info'); return; }
  if (!guaranteed) { showToast('확정인원을 입력해주세요.', 'info'); return; }
  if (!approved_by) { showToast('담당자를 선택해주세요.', 'warning'); document.getElementById('hq_approved_by')?.focus(); return; }

  const discount_pct   = parseFloat(document.getElementById('hq_discount_pct')?.value)   || 0;
  const discount_extra = parseInt(document.getElementById('hq_discount_extra')?.value) || 0;
  const fb_custom = getHqFbItems().map(item => ({
    label: item.label,
    price: item.price || 0,
    qty:   parseInt(document.getElementById(`hq_fb_${item.id}`)?.value) || 0,
  }));

  const body = { event_name, organizer, date_str, time_str, guaranteed_no: guaranteed,
    telephone, email, approved_by, room_type, venue_hours, banner_qty,
    discount_pct, discount_extra, fb_custom };

  const btn = document.getElementById('hotelSaveBtn');
  const isEdit = _editingSaveId !== null;
  if (btn) { btn.disabled = true; btn.textContent = isEdit ? '수정 중...' : '저장 중...'; }
  try {
    const url    = isEdit ? `/hotel-quote/saves/${_editingSaveId}` : '/hotel-quote/save';
    const method = isEdit ? 'PUT' : 'POST';
    await apiFetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    showToast(isEdit ? '견적서가 수정되었습니다.' : '견적서가 저장되었습니다.', 'success');
    if (isEdit) {
      cancelEditHotelQuote();  // 목록 탭으로 이동 포함
      loadSeminarSaves();       // 목록 새로고침
    }
  } catch (e) {
    showToast(e.message || '저장 실패', 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '💾 저장'; }
    _updateEditModeBanner();
  }
}

// ── F&B 항목 관리 ────────────────────────────────────────

function openFbItemsMgr() {
  renderFbMgrList();
  const modal = document.getElementById('fbMgrModal');
  if (modal) { modal.style.display = 'flex'; }
}

function closeFbItemsMgr() {
  const modal = document.getElementById('fbMgrModal');
  if (modal) modal.style.display = 'none';
}

function _fbMgrRowHtml(item, i) {
  const val   = item ? escHtml(item.label) : '';
  const price = item ? (item.price || 0) : 0;
  return `
    <div class="fb-mgr-row" draggable="true"
      style="display:flex;gap:5px;align-items:center;margin-bottom:4px;padding:4px 6px;background:var(--bg);border-radius:6px">
      <span class="fb-drag-handle"
        style="font-size:16px;color:#bbb;cursor:grab;padding:0 3px;user-select:none;flex-shrink:0;line-height:1"
        title="드래그하여 순서 변경">⠿</span>
      <span class="fb-mgr-num"
        style="font-size:11px;color:var(--text-secondary);min-width:18px;text-align:right;flex-shrink:0">${i + 1}</span>
      <input type="text" class="fb-mgr-label" placeholder="항목명" value="${val}" draggable="false"
        style="flex:1;padding:5px 8px;border:1px solid var(--border);border-radius:4px;font-size:12px;min-width:0" />
      <input type="number" class="fb-mgr-price" placeholder="단가" value="${price}" min="0" step="100" draggable="false"
        style="width:105px;padding:5px 8px;border:1px solid var(--border);border-radius:4px;font-size:12px;text-align:right;flex-shrink:0" />
      <button type="button" onclick="removeFbMgrRow(this)" draggable="false"
        style="padding:3px 8px;border:1px solid #fca5a5;border-radius:4px;background:#fff;color:#ef4444;font-size:12px;cursor:pointer;flex-shrink:0">삭제</button>
    </div>
  `;
}

function _fbMgrRenum() {
  document.querySelectorAll('#fbMgrList .fb-mgr-row').forEach((row, i) => {
    const n = row.querySelector('.fb-mgr-num');
    if (n) n.textContent = i + 1;
  });
}

function _setupFbMgrDrag(container) {
  let dragSrc = null;

  container.ondragstart = e => {
    // 입력/버튼에서 시작된 드래그는 무시
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'BUTTON') {
      e.preventDefault();
      return;
    }
    const row = e.target.closest('.fb-mgr-row');
    if (!row) return;
    dragSrc = row;
    e.dataTransfer.effectAllowed = 'move';
    setTimeout(() => { if (dragSrc) dragSrc.style.opacity = '0.4'; }, 0);
  };

  container.ondragover = e => {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    const row = e.target.closest('.fb-mgr-row');
    if (!row || row === dragSrc) return;
    container.querySelectorAll('.fb-mgr-row').forEach(r => {
      r.style.borderTop = '';
      r.style.borderBottom = '';
    });
    const rect = row.getBoundingClientRect();
    if (e.clientY < rect.top + rect.height / 2) {
      row.style.borderTop = '2px solid var(--accent, #38bdf8)';
    } else {
      row.style.borderBottom = '2px solid var(--accent, #38bdf8)';
    }
  };

  container.ondragleave = e => {
    if (!container.contains(e.relatedTarget)) {
      container.querySelectorAll('.fb-mgr-row').forEach(r => {
        r.style.borderTop = '';
        r.style.borderBottom = '';
      });
    }
  };

  container.ondrop = e => {
    e.preventDefault();
    container.querySelectorAll('.fb-mgr-row').forEach(r => {
      r.style.borderTop = '';
      r.style.borderBottom = '';
    });
    const row = e.target.closest('.fb-mgr-row');
    if (!row || row === dragSrc || !dragSrc) return;
    const rect = row.getBoundingClientRect();
    if (e.clientY < rect.top + rect.height / 2) {
      container.insertBefore(dragSrc, row);
    } else {
      container.insertBefore(dragSrc, row.nextSibling);
    }
    _fbMgrRenum();
  };

  container.ondragend = () => {
    container.querySelectorAll('.fb-mgr-row').forEach(r => {
      r.style.opacity    = '';
      r.style.borderTop  = '';
      r.style.borderBottom = '';
    });
    dragSrc = null;
  };
}

function renderFbMgrList() {
  const items = getHqFbItems();
  const container = document.getElementById('fbMgrList');
  if (!container) return;
  container.innerHTML = items.map((item, i) => _fbMgrRowHtml(item, i)).join('');
  _setupFbMgrDrag(container);
}

function addFbMgrRow() {
  const container = document.getElementById('fbMgrList');
  if (!container) return;
  const rows = container.querySelectorAll('.fb-mgr-row');
  if (rows.length >= 20) { showToast('최대 20개까지 등록 가능합니다.', 'info'); return; }
  const div = document.createElement('div');
  div.innerHTML = _fbMgrRowHtml(null, rows.length);
  container.appendChild(div.firstElementChild);
  // drag 이벤트는 container 레벨로 위임되어 있으므로 추가 설정 불필요
}

function removeFbMgrRow(btn) {
  btn.closest('.fb-mgr-row').remove();
  _fbMgrRenum();
}

async function saveFbItemsMgr() {
  const rows = document.querySelectorAll('#fbMgrList .fb-mgr-row');
  const items = [];
  rows.forEach((row, i) => {
    const label = row.querySelector('.fb-mgr-label')?.value.trim() || '';
    const price = parseInt(row.querySelector('.fb-mgr-price')?.value) || 0;
    if (!label) return;
    items.push({ label, price, note: '수량 입력' });
  });
  if (items.length === 0) { showToast('항목을 1개 이상 입력해주세요.', 'info'); return; }
  try {
    await apiFetch('/hotel-quote/fb-items', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items }),
    });
    _hqFbItemsCache = items.map((it, i) => ({ id: `srv_${i}`, ...it }));
    closeFbItemsMgr();
    initHqFbTbody();
    showToast('항목이 저장되었습니다. (전체 적용)', 'success');
  } catch(e) {
    showToast(e.message || '저장 실패', 'error');
  }
}

async function resetFbItems() {
  if (!confirm('기본값으로 초기화하시겠습니까?\n(서버에 저장된 항목이 삭제되고 기본 항목으로 돌아갑니다)')) return;
  try {
    await apiFetch('/hotel-quote/fb-items', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items: HQ_FB_ITEMS_DEFAULT.map(it => ({ label: it.label, price: it.price, note: it.note })) }),
    });
    _hqFbItemsCache = null;
    closeFbItemsMgr();
    initHqFbTbody();
    showToast('기본값으로 초기화되었습니다.', 'success');
  } catch(e) {
    showToast(e.message || '초기화 실패', 'error');
  }
}

const _CONTRACT_LABELS = {
  quote:     { text: '견적중',   color: '#6b7280', bg: '#f3f4f6' },
  contract:  { text: '계약완료', color: '#16a34a', bg: '#dcfce7' },
  cancelled: { text: '계약해지', color: '#dc2626', bg: '#fee2e2' },
};

function _contractBadge(status) {
  const s = _CONTRACT_LABELS[status] || _CONTRACT_LABELS.quote;
  return `<span style="padding:2px 8px;border-radius:10px;font-size:11px;font-weight:600;background:${s.bg};color:${s.color}">${s.text}</span>`;
}

function _contractActions(id, status) {
  const opts = [
    { value: 'quote',     label: '견적중' },
    { value: 'contract',  label: '계약완료' },
    { value: 'cancelled', label: '계약해지' },
  ];
  return `<select onchange="updateQuoteStatus(${id}, this.value)"
    style="padding:3px 6px;border:1px solid var(--border);border-radius:4px;font-size:11px;background:var(--surface);color:var(--text);cursor:pointer">
    ${opts.map(o => `<option value="${o.value}"${o.value === status ? ' selected' : ''}>${o.label}</option>`).join('')}
  </select>`;
}

let _seminarSavesAll     = [];
let _seminarSavesFilter  = 'all';
let _seminarManagerFilter = null;   // null = 전체, string = 특정 담당자명
let _selectedSaveIds     = new Set();

function _renderManagerFilterBtns() {
  const wrap = document.getElementById('sf_manager_btns');
  if (!wrap) return;
  // 목록에 있는 담당자명 추출 (중복 제거, 빈 값 제외)
  const managers = [...new Set(
    _seminarSavesAll.map(r => (r.approved_by || '').trim()).filter(Boolean)
  )].sort();

  const btnBase = 'padding:3px 10px;border-radius:12px;border:1px solid var(--border);font-size:11px;cursor:pointer;';
  const active  = btnBase + 'background:var(--accent);color:#fff;';
  const inactive = btnBase + 'background:var(--surface);color:var(--text);';

  let html = `<button style="${_seminarManagerFilter === null ? active : inactive}" onclick="setManagerFilter(null)">전체</button>`;
  managers.forEach(m => {
    html += `<button style="${_seminarManagerFilter === m ? active : inactive}" onclick="setManagerFilter('${escHtml(m)}')">${escHtml(m)}</button>`;
  });
  wrap.innerHTML = html;
}

function setManagerFilter(name) {
  _seminarManagerFilter = name;
  _renderManagerFilterBtns();
  _renderSeminarSaves();
  _updateExportBtn();
}

function setSavesFilter(status) {
  _seminarSavesFilter = status;
  // 버튼 스타일 업데이트
  ['all','quote','contract','cancelled'].forEach(s => {
    const btn = document.getElementById(`sf_${s}`);
    if (!btn) return;
    const active = s === status;
    btn.style.background   = active ? 'var(--accent)'   : 'var(--surface)';
    btn.style.color        = active ? '#fff'             : 'var(--text)';
    btn.style.borderColor  = active ? 'var(--accent)'   : 'var(--border)';
  });
  _renderSeminarSaves();
  _updateExportBtn();
}

function _renderSeminarSaves() {
  const list = document.getElementById('seminarSaveList');
  if (!list) return;

  let rows = _seminarSavesFilter === 'all'
    ? _seminarSavesAll
    : _seminarSavesAll.filter(r => (r.contract_status || 'quote') === _seminarSavesFilter);

  // 담당자 필터 추가 적용
  if (_seminarManagerFilter !== null) {
    rows = rows.filter(r => (r.approved_by || '').trim() === _seminarManagerFilter);
  }

  // 건수 표시
  const countEl = document.getElementById('sf_count');
  if (countEl) countEl.textContent = `${rows.length}건`;

  if (!rows.length) {
    list.innerHTML = '<div class="empty-msg">해당 조건의 견적서가 없습니다.</div>';
    _updateExportBtn();
    return;
  }

  const ROOM_LABELS = { conf7: '7층 컨퍼런스7', conf16: '16층 컨퍼런스16', glass: '7층 글라스룸2' };
  const visibleIds  = rows.map(r => r.id);
  const allChecked  = visibleIds.length > 0 && visibleIds.every(id => _selectedSaveIds.has(id));

  list.innerHTML = `
    <table style="width:100%;border-collapse:collapse;font-size:13px">
      <thead>
        <tr style="border-bottom:2px solid var(--border);text-align:left;background:var(--bg)">
          <th style="padding:8px 10px;width:32px">
            <input type="checkbox" id="sf_chk_all" ${allChecked ? 'checked' : ''}
              onchange="toggleSelectAll(this.checked)"
              title="현재 목록 전체 선택" style="cursor:pointer" />
          </th>
          <th style="padding:8px 10px">행사명</th>
          <th style="padding:8px 10px">행사일자</th>
          <th style="padding:8px 10px">장소</th>
          <th style="padding:8px 10px">주최사</th>
          <th style="padding:8px 10px">담당자</th>
          <th style="padding:8px 10px">계약 상태</th>
          <th style="padding:8px 10px">저장일</th>
          <th style="padding:8px 10px"></th>
        </tr>
      </thead>
      <tbody>
        ${rows.map(r => {
          const hasForm = !!r.form_data;
          const st      = r.contract_status || 'quote';
          const checked = _selectedSaveIds.has(r.id);
          return `
          <tr style="border-bottom:1px solid var(--border);background:${checked ? '#f0fdf4' : ''}">
            <td style="padding:8px 10px;text-align:center">
              <input type="checkbox" ${checked ? 'checked' : ''}
                onchange="toggleSaveSelect(${r.id}, this.checked)"
                style="cursor:pointer" />
            </td>
            <td style="padding:8px 10px;font-weight:500">${escHtml(r.event_name)}</td>
            <td style="padding:8px 10px;white-space:nowrap">${escHtml(r.date_str)}</td>
            <td style="padding:8px 10px">${escHtml(ROOM_LABELS[r.room_type] || r.room_type)}</td>
            <td style="padding:8px 10px">${escHtml(r.organizer)}</td>
            <td style="padding:8px 10px;font-weight:500">${escHtml(r.approved_by || '-')}</td>
            <td style="padding:8px 10px">
              <div style="display:flex;flex-direction:column;gap:4px;align-items:flex-start">
                ${_contractBadge(st)}
                ${_contractActions(r.id, st)}
              </div>
            </td>
            <td style="padding:8px 10px;white-space:nowrap;font-size:12px;color:var(--text-secondary)">${escHtml((r.created_at||'').slice(0,10))}</td>
            <td style="padding:8px 10px;white-space:nowrap">
              <div style="display:flex;gap:4px;flex-wrap:wrap">
                <button style="padding:4px 9px;font-size:11px;border:1px solid var(--border);border-radius:4px;background:var(--surface);cursor:pointer"
                  onclick="downloadSeminarSave(${r.id})">📥 다운로드</button>
                <button style="padding:4px 9px;font-size:11px;border:1px solid #93c5fd;border-radius:4px;background:#eff6ff;color:#2563eb;cursor:pointer${hasForm ? '' : ';opacity:0.4;cursor:not-allowed'}"
                  onclick="${hasForm ? `editSeminarSave(${r.id})` : ''}" ${hasForm ? '' : 'title="수정 불가 (이전 저장)"'}>✏️ 수정</button>
              </div>
            </td>
          </tr>`;
        }).join('')}
      </tbody>
    </table>`;

  _updateExportBtn();
}

async function loadSeminarSaves() {
  const list = document.getElementById('seminarSaveList');
  if (!list) return;
  list.innerHTML = '<div class="empty-msg">불러오는 중...</div>';
  try {
    _seminarSavesAll = await apiFetch('/hotel-quote/saves');
    // 삭제된 항목의 선택 상태 정리
    const validIds = new Set(_seminarSavesAll.map(r => r.id));
    _selectedSaveIds.forEach(id => { if (!validIds.has(id)) _selectedSaveIds.delete(id); });
    _renderManagerFilterBtns();           // 담당자 필터 버튼 갱신
    setSavesFilter(_seminarSavesFilter);  // 현재 필터 유지하며 렌더
  } catch (e) {
    list.innerHTML = `<div class="empty-msg" style="color:#ef4444">${e.message || '불러오기 실패'}</div>`;
  }
}

// ── 체크박스 선택 관련 ─────────────────────────────
function _getVisibleRows() {
  let rows = _seminarSavesFilter === 'all'
    ? _seminarSavesAll
    : _seminarSavesAll.filter(r => (r.contract_status || 'quote') === _seminarSavesFilter);
  if (_seminarManagerFilter !== null) {
    rows = rows.filter(r => (r.approved_by || '').trim() === _seminarManagerFilter);
  }
  return rows;
}

function toggleSelectAll(checked) {
  _getVisibleRows().forEach(r => {
    if (checked) _selectedSaveIds.add(r.id);
    else _selectedSaveIds.delete(r.id);
  });
  _renderSeminarSaves();
}

function toggleSaveSelect(id, checked) {
  if (checked) _selectedSaveIds.add(id);
  else _selectedSaveIds.delete(id);
  const rows = _getVisibleRows();
  const allChk = document.getElementById('sf_chk_all');
  if (allChk) allChk.checked = rows.length > 0 && rows.every(r => _selectedSaveIds.has(r.id));
  _updateExportBtn();
}

function _updateExportBtn() {
  const btn = document.getElementById('sf_export_btn');
  if (!btn) return;
  const n = _selectedSaveIds.size;
  btn.textContent = `📊 선택 내보내기 (${n}건)`;
  btn.disabled    = n === 0;
  btn.style.opacity = n === 0 ? '0.4' : '1';
  btn.style.cursor  = n === 0 ? 'default' : 'pointer';
}

async function exportSeminarExcel() {
  if (_selectedSaveIds.size === 0) return;
  try {
    const resp = await fetch(`${API}/hotel-quote/export-excel`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${state.token}`,
      },
      body: JSON.stringify({ ids: [..._selectedSaveIds] }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || '내보내기 실패');
    }
    const disp = resp.headers.get('content-disposition') || '';
    const match = disp.match(/filename\*?=(?:UTF-8'')?["']?([^"';\n]+)/i);
    const today = new Date().toISOString().slice(0,10).replace(/-/g,'');
    const filename = match ? decodeURIComponent(match[1]) : `세미나견적_고객목록_${today}.xlsx`;
    const blob = await resp.blob();
    const url  = URL.createObjectURL(blob);
    const a    = document.createElement('a'); a.href = url; a.download = filename; a.click();
    URL.revokeObjectURL(url);
    showToast(`${_selectedSaveIds.size}건 엑셀 저장 완료`, 'success');
  } catch (e) { showToast(e.message, 'error'); }
}

async function downloadSeminarSave(id) {
  try {
    const resp = await fetch(`${API}/hotel-quote/saves/${id}/download`, {
      headers: { 'Authorization': `Bearer ${state.token}` },
    });
    if (!resp.ok) throw new Error('다운로드 실패');
    const disp = resp.headers.get('content-disposition') || '';
    const match = disp.match(/filename\*?=(?:UTF-8'')?["']?([^"';\n]+)/i);
    const filename = match ? decodeURIComponent(match[1]) : `seminar_quote_${id}.xlsx`;
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a'); a.href = url; a.download = filename; a.click();
    URL.revokeObjectURL(url);
  } catch (e) { showToast(e.message, 'error'); }
}

async function deleteSeminarSave(id) {
  if (!confirm('이 견적서를 삭제하시겠습니까?')) return;
  try {
    await apiFetch(`/hotel-quote/saves/${id}`, { method: 'DELETE' });
    showToast('삭제되었습니다.', 'success');
    loadSeminarSaves();
  } catch (e) { showToast(e.message, 'error'); }
}

async function updateQuoteStatus(id, status) {
  try {
    await apiFetch(`/hotel-quote/saves/${id}/status`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status }),
    });
    const s = _CONTRACT_LABELS[status] || _CONTRACT_LABELS.quote;
    showToast(`"${s.text}"(으)로 변경되었습니다.`, 'success');
    loadSeminarSaves();
  } catch (e) { showToast(e.message, 'error'); }
}

function editSeminarSave(id) {
  const row = _seminarSavesAll.find(r => r.id === id);
  if (!row || !row.form_data) { showToast('수정 데이터를 불러올 수 없습니다.', 'error'); return; }
  let fd;
  try { fd = typeof row.form_data === 'string' ? JSON.parse(row.form_data) : row.form_data; }
  catch(e) { showToast('데이터 파싱 오류', 'error'); return; }
  _editingSaveId = id;
  loadHotelQuoteFormData(fd);
}

function cancelEditHotelQuote() {
  _editingSaveId   = null;
  _fbItemsOverride = null;
  initHqFbTbody();
  _updateEditModeBanner();
  // 수정 취소 시 목록 탭으로 자동 이동
  showTab('seminar');
}

function _updateEditModeBanner() {
  const banner = document.getElementById('hq_edit_banner');
  if (!banner) return;
  if (_editingSaveId !== null) {
    banner.style.display = 'flex';
    const label = banner.querySelector('#hq_edit_banner_label');
    if (label) label.textContent = `수정 모드 — 저장 시 기존 견적서(#${_editingSaveId})가 업데이트됩니다.`;
    const saveBtn = document.getElementById('hotelSaveBtn');
    if (saveBtn) saveBtn.textContent = '💾 수정 저장';
  } else {
    banner.style.display = 'none';
    const saveBtn = document.getElementById('hotelSaveBtn');
    if (saveBtn) saveBtn.textContent = '💾 저장';
  }
}

function loadHotelQuoteFormData(fd) {
  showTab('hotel');
  setTimeout(() => {
    initHotelQuoteTab();

    const setVal = (id, val) => { const el = document.getElementById(id); if (el) el.value = val ?? ''; };
    setVal('hq_event_name',  fd.event_name);
    setVal('hq_organizer',   fd.organizer);
    setVal('hq_tel',         fd.telephone);
    setVal('hq_guaranteed',  fd.guaranteed_no);
    setVal('hq_venue_hours', fd.venue_hours);
    setVal('hq_banner_qty',  fd.banner_qty);
    setVal('hq_approved_by', fd.approved_by);

    // 날짜
    if (fd.date_str) {
      const [y, m, d] = fd.date_str.split('-');
      setVal('hq_date_y', y || '');
      setVal('hq_date_m', m ? String(parseInt(m)) : '');
      setVal('hq_date_d', d ? String(parseInt(d)) : '');
      setVal('hq_date', fd.date_str);
    }

    // 시간 — 피커 형식이면 피커 모드, 아니면 수동 모드
    if (fd.time_str) {
      const mt = document.getElementById('hq_time_manual_toggle');
      const canUsePicker = _tryRestoreTimePicker(fd.time_str);
      if (canUsePicker) {
        // 피커 모드로 설정
        if (mt && mt.checked) { mt.checked = false; toggleHqTimeManual(); }
        else { toggleHqTimeManual(); }  // 피커 UI 갱신
        updateHqTime();
      } else {
        // 수동 모드로 전환
        if (mt && !mt.checked) { mt.checked = true; toggleHqTimeManual(); }
        setVal('hq_time', fd.time_str);
      }
    }

    // 룸 타입
    const roomRadio = document.querySelector(`input[name="hq_room"][value="${fd.room_type || 'conf7'}"]`);
    if (roomRadio) { roomRadio.checked = true; onHotelRoomChange(); }

    // 이메일
    if (fd.email) {
      const [eid, edom] = fd.email.split('@');
      setVal('hq_email_id', eid || '');
      setVal('hq_email', fd.email);
      const domText = document.getElementById('hq_email_domain_text');
      if (domText) domText.textContent = edom || '직접입력';
    }

    // 할인
    setVal('hq_discount_pct',   fd.discount_pct   || 0);
    setVal('hq_discount_extra', fd.discount_extra || 0);

    // F&B — fb_custom 항목과 수량 복원
    if (fd.fb_custom && fd.fb_custom.length > 0) {
      _fbItemsOverride = fd.fb_custom.map((ci, idx) => ({
        id: `edit_${idx}`, label: ci.label || '', price: ci.price || 0, note: '수량 입력',
      }));
      initHqFbTbody();
      fd.fb_custom.forEach((ci, idx) => {
        const el = document.getElementById(`hq_fb_edit_${idx}`);
        if (el) el.value = ci.qty || 0;
      });
    }

    calcHotelQuote();
    _updateEditModeBanner();
    document.getElementById('hq_edit_banner')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, 80);
}

// ── 레이아웃 자동화 탭 ──────────────────────────────
let _layoutIframeLoaded = false;
function initLayoutTab() {
  const iframe = document.getElementById('layoutIframe');
  if (!iframe) return;
  if (!_layoutIframeLoaded) {
    _layoutIframeLoaded = true;
    iframe.addEventListener('load', () => {
      try {
        iframe.contentWindow.localStorage.setItem('ai_token', state.token || '');
      } catch(_) {}
    });
  } else {
    try {
      iframe.contentWindow.localStorage.setItem('ai_token', state.token || '');
    } catch(_) {}
  }
}

// ── 관리자 채팅 로그 ──────────────────────────────────────────

let _adminChatPage = 1;

async function initChatLogSection() {
  const role = state.currentUser?.role;
  if (!['super_admin', 'dept_admin'].includes(role)) return;

  const deptSel = document.getElementById('chatLogDeptFilter');
  const userSel = document.getElementById('chatLogUserFilter');
  if (!deptSel || !userSel) return;

  deptSel.innerHTML = '<option value="">전체 부서</option>';
  userSel.innerHTML = '<option value="">전체 사용자</option>';

  try {
    // 부서 목록 구성
    const allDepts = [];
    for (const co of (state.companies || [])) {
      try {
        const depts = await apiFetch(`/departments/?company_id=${co.id}`);
        depts.forEach(d => allDepts.push({ ...d, companyName: co.name }));
      } catch { /* silent */ }
    }

    if (role === 'super_admin') {
      allDepts.forEach(d => {
        deptSel.innerHTML += `<option value="${d.id}">${escHtml(d.companyName)} > ${escHtml(d.name)}</option>`;
      });
    } else {
      // dept_admin: 자신의 담당 부서만 표시
      const myUser = state.currentUser;
      const myDeptIds = [myUser.department_id].filter(Boolean);
      // extra_dept_ids는 서버가 처리하므로 여기서는 기본 부서만
      allDepts
        .filter(d => myDeptIds.includes(d.id))
        .forEach(d => {
          deptSel.innerHTML += `<option value="${d.id}">${escHtml(d.name)}</option>`;
        });
    }

    // 사용자 목록 (관리자는 자신의 부서 유저만 받음)
    const users = await apiFetch('/users/');
    users.forEach(u => {
      userSel.innerHTML += `<option value="${u.id}">${escHtml(u.display_name || u.username)}</option>`;
    });
  } catch(e) { console.warn('initChatLogSection error:', e); }

  loadAdminChatSessions(1);
}

async function loadAdminChatSessions(page) {
  _adminChatPage = page || 1;
  const deptId = document.getElementById('chatLogDeptFilter')?.value || '';
  const userId = document.getElementById('chatLogUserFilter')?.value || '';

  let url = `/chat/admin/sessions?page=${_adminChatPage}&limit=20`;
  if (deptId) url += `&department_id=${deptId}`;
  if (userId) url += `&user_id=${userId}`;

  const list = document.getElementById('chatLogSessionList');
  if (!list) return;
  list.innerHTML = '<div style="padding:12px;color:var(--text-secondary);font-size:13px">불러오는 중...</div>';

  // 상세 패널 닫기
  closeChatLogDetail();

  try {
    const sessions = await apiFetch(url);
    if (!sessions.length) {
      list.innerHTML = '<div style="padding:12px;color:var(--text-secondary);font-size:13px">채팅 기록이 없습니다.</div>';
      document.getElementById('chatLogPageInfo').textContent = '';
      document.getElementById('chatLogPrevBtn').style.display = 'none';
      document.getElementById('chatLogNextBtn').style.display = 'none';
      return;
    }

    list.innerHTML = sessions.map(s => `
      <div class="admin-list-item" onclick="loadAdminSessionMessages(${s.id}, '${escHtml(s.user_display_name)} · ${escHtml(s.title)}')"
           style="cursor:pointer;padding:10px 12px;border-bottom:1px solid var(--border)">
        <div style="display:flex;justify-content:space-between;align-items:center">
          <div>
            <span style="font-weight:600;font-size:13px">${escHtml(s.user_display_name)}</span>
            <span style="font-size:11px;color:var(--text-secondary);margin-left:6px">${escHtml(s.department_name)}</span>
          </div>
          <span style="font-size:11px;color:var(--text-secondary)">${new Date(s.updated_at).toLocaleDateString('ko-KR', {month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})}</span>
        </div>
        <div style="font-size:12px;color:var(--text-secondary);margin-top:3px">
          ${escHtml(s.title)} &nbsp;·&nbsp; 메시지 ${s.message_count}개
        </div>
      </div>`).join('');

    document.getElementById('chatLogPageInfo').textContent = `${_adminChatPage}페이지`;
    document.getElementById('chatLogPrevBtn').style.display = _adminChatPage > 1 ? 'inline-flex' : 'none';
    document.getElementById('chatLogNextBtn').style.display = sessions.length === 20 ? 'inline-flex' : 'none';
  } catch(e) {
    list.innerHTML = `<div style="padding:12px;color:#ef4444;font-size:13px">오류: ${escHtml(String(e))}</div>`;
  }
}

function adminChatLogPage(delta) {
  loadAdminChatSessions(_adminChatPage + delta);
}

async function loadAdminSessionMessages(sessionId, label) {
  const detail = document.getElementById('chatLogDetail');
  const msgs = document.getElementById('chatLogMessages');
  const titleEl = document.getElementById('chatLogDetailTitle');
  if (!detail || !msgs) return;

  titleEl.textContent = label;
  msgs.innerHTML = '<div style="color:var(--text-secondary);font-size:13px">불러오는 중...</div>';
  detail.style.display = 'block';
  document.getElementById('chatLogSessionList').style.display = 'none';

  try {
    const messages = await apiFetch(`/chat/admin/sessions/${sessionId}/messages`);
    if (!messages.length) {
      msgs.innerHTML = '<div style="color:var(--text-secondary);font-size:13px">메시지가 없습니다.</div>';
      return;
    }
    msgs.innerHTML = messages.map(m => `
      <div style="background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:12px">
        <div style="font-size:11px;color:var(--text-secondary);margin-bottom:6px">
          ${new Date(m.created_at).toLocaleString('ko-KR')}
          ${m.used_websearch ? ' &nbsp;🌐 웹검색 사용' : ''}
        </div>
        <div style="font-size:13px;font-weight:600;color:var(--text);margin-bottom:8px">Q. ${escHtml(m.question)}</div>
        <div style="font-size:13px;color:var(--text-secondary);white-space:pre-wrap;line-height:1.6">${escHtml(m.answer)}</div>
      </div>`).join('');
  } catch(e) {
    msgs.innerHTML = `<div style="color:#ef4444;font-size:13px">오류: ${escHtml(String(e))}</div>`;
  }
}

function closeChatLogDetail() {
  const detail = document.getElementById('chatLogDetail');
  const list = document.getElementById('chatLogSessionList');
  if (detail) detail.style.display = 'none';
  if (list) list.style.display = 'block';
}
