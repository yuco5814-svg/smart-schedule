const state = {
  pending: [],
  completed: [],
  activeTab: 'pending',
  currentTask: null,
  settings: {},
  reminderTimes: ['09:00', '12:00', '18:00'],
  fx: {
    loaded: false,
    rates: {},
    currencies: [],
    from: 'USD',
    to: 'CNY',
    provider: '',
    updated_at: '',
  },
};

const $ = (id) => document.getElementById(id);

function showToast(msg, duration = 2600) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add('hidden'), duration);
}

function toDatetimeLocalValue(date) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function setQuickDeadline(type) {
  const now = new Date();
  const target = new Date(now);
  if (type === 'tonight') {
    target.setHours(20, 0, 0, 0);
    if (target <= now) target.setDate(target.getDate() + 1);
  } else if (type === 'tomorrow') {
    target.setDate(target.getDate() + 1);
    target.setHours(18, 0, 0, 0);
  } else if (type === '3days') {
    target.setDate(target.getDate() + 3);
    target.setHours(18, 0, 0, 0);
  } else if (type === 'week') {
    target.setDate(target.getDate() + 7);
    target.setHours(18, 0, 0, 0);
  }
  $('deadlineInput').value = toDatetimeLocalValue(target);
}

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  if (res.status === 401 && url !== '/api/auth/login') {
    $('loginModal')?.classList.remove('hidden');
    throw new Error('请先输入访问口令');
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
    throw new Error(err.detail || '请求失败');
  }
  return res.json();
}

async function loadTasks() {
  try {
    const data = await api('/api/tasks');
    state.pending = data.pending || [];
    state.completed = data.completed || [];
    $('statPending').textContent = data.summary.pending_count;
    $('statCritical').textContent = data.summary.critical_count;
    $('statOverdue').textContent = data.summary.overdue_count;
    $('statCompleted').textContent = data.summary.completed_count;
    renderTaskList();
  } catch (e) {
    showToast(`加载失败：${e.message}`);
  }
}

async function checkOllamaStatus() {
  try {
    const status = await api('/api/ai/status');
    const badge = $('ollamaStatusBadge');
    const text = $('ollamaStatusText');
    if (status.provider === 'api') {
      if (status.online) {
        badge.classList.add('online');
        text.textContent = `云端 API 就绪 (${status.configured_model})`;
      } else {
        badge.classList.remove('online');
        text.textContent = '规则补全模式（点右上角 ⚙️ 填 API Key）';
      }
      return;
    }
    if (status.online) {
      badge.classList.add('online');
      text.textContent = status.has_configured_model
        ? `Ollama 就绪 (${status.configured_model})`
        : `Ollama 在线（待拉取 ${status.configured_model}）`;
    } else {
      badge.classList.remove('online');
      text.textContent = '规则补全模式（Ollama 未启动）';
    }
    renderDetectedModels(status.models || []);
  } catch {
    $('ollamaStatusText').textContent = '规则补全模式';
  }
}

function renderDetectedModels(models) {
  const container = $('detectedModels');
  if (!container) return;
  if (!models.length) {
    container.innerHTML = '<span style="font-size:12px;color:#6b7280">未检测到已运行的本地 Ollama 模型</span>';
    return;
  }
  container.innerHTML = models
    .map((m) => `<button type="button" class="chip" data-model="${escapeHtml(m)}">${escapeHtml(m)}</button>`)
    .join('');
  container.querySelectorAll('.chip').forEach((btn) => {
    btn.addEventListener('click', () => {
      $('setOllamaModel').value = btn.dataset.model;
    });
  });
}

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function formatDeadlineDisplay(iso) {
  if (!iso) return '';
  return iso.replace('T', ' ').slice(0, 16);
}

function renderTaskList() {
  const container = $('taskList');
  const list = state.activeTab === 'pending' ? state.pending : state.completed;

  if (!list.length) {
    container.innerHTML =
      state.activeTab === 'pending'
        ? '<div class="empty-state">还没有待办任务，在上方输入事项并选择截止时间吧 ✨</div>'
        : '<div class="empty-state">暂无已完成任务</div>';
    return;
  }

  container.innerHTML = list
    .map((task) => {
      const sc = task.score;
      const isDone = task.status === 'completed';
      const subs = task.subtasks || [];
      const doneSubs = subs.filter((s) => s.done).length;
      const subText = subs.length ? `<span class="meta-tag">☑ ${doneSubs}/${subs.length}</span>` : '';
      let alertTag = '';
      if (!isDone) {
        if (task.reminded_3h) {
          alertTag = '<span class="meta-tag" style="background:#fef2f2;color:#dc2626;">🚨 已发3h提醒</span>';
        } else if (task.reminded_6h) {
          alertTag = '<span class="meta-tag" style="background:#fff7ed;color:#ea580c;">⏰ 已发6h提醒</span>';
        }
      }

      return `
        <article class="task-card level-${sc.level} ${isDone ? 'completed' : ''}" data-id="${task.id}">
          <div class="task-check ${isDone ? 'checked' : ''}" data-action="toggle" data-id="${task.id}" title="完成/取消">
            ${isDone ? '✓' : ''}
          </div>
          <div class="task-main">
            <div class="task-top">
              <div class="task-title">${escapeHtml(task.title)}</div>
              ${
                isDone
                  ? '<span class="level-badge low">已完成</span>'
                  : `<span class="level-badge ${sc.level}">${sc.level_label} · ${sc.total_score}</span>`
              }
            </div>
            ${task.description ? `<div class="task-desc">${escapeHtml(task.description)}</div>` : ''}
            <div class="task-bottom">
              <div class="task-meta">
                <span class="${sc.is_overdue && !isDone ? 'meta-overdue' : ''}">⏰ ${escapeHtml(sc.time_remaining_text)}</span>
                <span class="meta-tag">${escapeHtml(task.category || '日常')}</span>
                <span>👁 ${task.view_count}</span>
                ${subText}
                ${alertTag}
              </div>
              <button type="button" class="complete-pill-btn ${isDone ? 'done' : ''}" data-action="toggle" data-id="${task.id}">
                ${isDone ? '↩ 恢复待办' : '✓ 已完成'}
              </button>
            </div>
          </div>
        </article>
      `;
    })
    .join('');

  container.querySelectorAll('.task-card').forEach((card) => {
    card.addEventListener('click', async (e) => {
      const toggleBtn = e.target.closest('[data-action="toggle"]');
      const id = Number(card.dataset.id);
      if (toggleBtn) {
        e.stopPropagation();
        await toggleTaskDone(id);
        return;
      }
      await openTaskDetailWithBoost(id);
    });
  });
}

async function toggleTaskDone(taskId) {
  const task = [...state.pending, ...state.completed].find((t) => t.id === taskId);
  if (!task) return;
  const nextStatus = task.status === 'completed' ? 'pending' : 'completed';
  await api(`/api/tasks/${taskId}`, {
    method: 'PATCH',
    body: JSON.stringify({ status: nextStatus }),
  });
  showToast(nextStatus === 'completed' ? '🎉 任务已完成！' : '已恢复为待办');
  await loadTasks();
}

async function openTaskDetailWithBoost(taskId) {
  try {
    const res = await api(`/api/tasks/${taskId}/view`, { method: 'POST' });
    const task = res.task;
    if (task.status === 'pending') {
      if (res.boosted) {
        const delta = res.score_delta > 0 ? ` +${res.score_delta} 分` : '';
        showToast(`✨ 已记录关注，动态重要度提升${delta}`);
      } else if (res.cooldown_remaining_sec > 0) {
        const mins = Math.ceil(res.cooldown_remaining_sec / 60);
        showToast(`👁 刚刚已提升过关注度（${mins}分钟内防误触冷却）`, 1800);
      }
    }
    openDetailModal(task);
    await loadTasks();
  } catch (e) {
    showToast(`打开失败：${e.message}`);
  }
}

function openDetailModal(task) {
  state.currentTask = JSON.parse(JSON.stringify(task));
  const sc = task.score;

  const badge = $('detailLevelBadge');
  badge.className = `level-badge ${sc.level}`;
  badge.textContent = sc.level_label;

  $('detailTotalScore').textContent = sc.total_score;
  $('detailTimeRemaining').textContent = `${sc.time_remaining_text}（${formatDeadlineDisplay(task.deadline)}）`;
  $('detailViewCount').textContent = `👁 已点击查看 ${task.view_count} 次`;

  $('valBase').textContent = sc.base_score;
  $('valUrgency').textContent = sc.urgency_score;
  $('valAttention').textContent = sc.attention_score;

  $('barBase').style.width = `${Math.min(100, (sc.base_score / 30) * 100)}%`;
  $('barUrgency').style.width = `${Math.min(100, (sc.urgency_score / 65) * 100)}%`;
  $('barAttention').style.width = `${Math.min(100, (sc.attention_score / 20) * 100)}%`;

  $('detailTitle').value = task.title || '';
  $('detailDeadline').value = (task.deadline || '').replace(' ', 'T').slice(0, 16);
  $('detailCategory').value = task.category || '日常';
  $('detailDesc').value = task.description || '';
  $('btnToggleDone').textContent = task.status === 'completed' ? '恢复待办' : '标记完成';

  renderDetailSubtasks();
  $('detailModal').classList.remove('hidden');
}

function renderDetailSubtasks() {
  const listEl = $('detailSubtaskList');
  const subs = state.currentTask?.subtasks || [];
  if (!subs.length) {
    listEl.innerHTML = '<div style="font-size:12.5px;color:#9ca3af;padding:4px 0">暂无子步骤</div>';
    return;
  }
  listEl.innerHTML = subs
    .map(
      (s, idx) => `
      <div class="subtask-item ${s.done ? 'done' : ''}">
        <input type="checkbox" ${s.done ? 'checked' : ''} data-idx="${idx}" />
        <span>${escapeHtml(s.text)}</span>
        <button type="button" class="subtask-del" data-del="${idx}">✕</button>
      </div>
    `
    )
    .join('');

  listEl.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
    cb.addEventListener('change', async () => {
      const idx = Number(cb.dataset.idx);
      state.currentTask.subtasks[idx].done = cb.checked;
      renderDetailSubtasks();
      await api(`/api/tasks/${state.currentTask.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ subtasks: state.currentTask.subtasks }),
      });
      await loadTasks();
    });
  });

  listEl.querySelectorAll('.subtask-del').forEach((btn) => {
    btn.addEventListener('click', () => {
      const idx = Number(btn.dataset.del);
      state.currentTask.subtasks.splice(idx, 1);
      renderDetailSubtasks();
    });
  });
}

async function handleAIComplete() {
  const raw = $('rawInput').value.trim();
  const deadline = $('deadlineInput').value;
  if (!raw) {
    showToast('请先输入简短事项，如：报销、体检');
    $('rawInput').focus();
    return;
  }
  const btn = $('btnAIComplete');
  btn.disabled = true;
  btn.textContent = '✨ 正在理解意图...';
  try {
    const res = await api('/api/ai/complete', {
      method: 'POST',
      body: JSON.stringify({ raw_input: raw, deadline }),
    });
    $('aiSourceTag').textContent =
      res.source === 'cloud_api'
        ? '☁️ 云端大模型补全'
        : res.source === 'ollama'
        ? '🤖 Ollama 本地模型补全'
        : '✨ 智能规则补全';
    $('aiHintText').textContent = res.hint || '';
    $('previewTitle').value = res.title || raw;
    $('previewDesc').value = res.description || '';
    $('previewCategory').value = res.category || '日常';
    $('previewImportance').value = res.base_importance ?? 5.5;
    $('previewSubtasks').value = (res.subtasks || []).map((s) => s.text).join('\n');
    $('aiPreview').classList.remove('hidden');
  } catch (e) {
    showToast(`补全失败：${e.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '✨ AI 补全真实意图';
  }
}

async function handleQuickAdd() {
  const raw = $('rawInput').value.trim();
  const deadline = $('deadlineInput').value;
  if (!raw) {
    showToast('请输入任务内容');
    $('rawInput').focus();
    return;
  }
  if (!deadline) {
    showToast('请选择截止时间');
    return;
  }
  await api('/api/tasks', {
    method: 'POST',
    body: JSON.stringify({ title: raw, raw_input: raw, deadline }),
  });
  $('rawInput').value = '';
  $('aiPreview').classList.add('hidden');
  showToast('✅ 已添加并自动评估重要性');
  await loadTasks();
}

async function handleConfirmAIAdd() {
  const title = $('previewTitle').value.trim();
  const deadline = $('deadlineInput').value;
  if (!title || !deadline) {
    showToast('请确保标题和截止时间完整');
    return;
  }
  const subtasks = $('previewSubtasks')
    .value.split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .map((text) => ({ text, done: false }));

  await api('/api/tasks', {
    method: 'POST',
    body: JSON.stringify({
      title,
      raw_input: $('rawInput').value.trim() || title,
      description: $('previewDesc').value.trim(),
      category: $('previewCategory').value.trim() || '日常',
      base_importance: parseFloat($('previewImportance').value) || 5.5,
      deadline,
      subtasks,
    }),
  });
  $('rawInput').value = '';
  $('aiPreview').classList.add('hidden');
  showToast('✨ 已采纳意图补全并加入排序');
  await loadTasks();
}

function parseTimeSlots(raw) {
  const arr = String(raw || '')
    .split(/[,，;\s]+/)
    .map((s) => s.trim())
    .filter((s) => /^\d{2}:\d{2}$/.test(s));
  const unique = [...new Set(arr)].sort();
  return unique.length ? unique : ['09:00', '12:00', '18:00'];
}

function renderReminderTimeChips() {
  const el = $('reminderTimeChips');
  if (!el) return;
  el.innerHTML = state.reminderTimes
    .map(
      (t) => `
      <span class="time-chip">
        ⏰ ${escapeHtml(t)}
        <button type="button" data-del-time="${escapeHtml(t)}" title="删除">✕</button>
      </span>
    `
    )
    .join('');
  el.querySelectorAll('[data-del-time]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (state.reminderTimes.length <= 1) {
        showToast('至少保留 1 个提醒时间点');
        return;
      }
      state.reminderTimes = state.reminderTimes.filter((x) => x !== btn.dataset.delTime);
      renderReminderTimeChips();
    });
  });
}

function syncProviderUI() {
  const provider = $('setAiProvider').value;
  $('apiSettingsBox').classList.toggle('hidden', provider !== 'api');
  $('ollamaSettingsBox').classList.toggle('hidden', provider !== 'ollama');
}

async function openSettingsModal() {
  try {
    const data = await api('/api/settings');
    state.settings = data.settings;
    const s = data.settings;
    $('setAiProvider').value = s.ai_provider || 'api';
    $('setApiBaseUrl').value = s.api_base_url || 'https://api.deepseek.com/v1';
    $('setApiKey').value = s.api_key || '';
    $('setApiModel').value = s.api_model || 'deepseek-chat';
    $('setOllamaUrl').value = s.ollama_url || 'http://localhost:11434';
    $('setOllamaModel').value = s.ollama_model || 'qwen2.5:3b';
    syncProviderUI();
    $('setReminderEnabled').value = s.reminder_enabled || 'true';
    state.reminderTimes = parseTimeSlots(s.reminder_time || '09:00,12:00,18:00');
    renderReminderTimeChips();
    $('setNtfyTopic').value = s.ntfy_topic || '';
    $('setWebhookUrl').value = s.webhook_url || '';
    $('setWecomWebhook').value = s.wecom_webhook_url || '';
    $('setEmailResendKey').value = s.email_resend_key || '';
    $('setEmailHost').value = s.email_smtp_host || 'smtp.qq.com';
    $('setEmailPort').value = s.email_smtp_port || '465';
    $('setEmailUser').value = s.email_user || '';
    $('setEmailPass').value = s.email_pass || '';
    $('setEmailTo').value = s.email_to || '';
    $('setCooldown').value = s.click_cooldown_minutes ?? '5';

    const port = location.port || '8000';
    const lanList = $('lanIpList');
    const ips = data.lan_ips || [];
    if (!ips.length) {
      lanList.innerHTML = '<div class="lan-item">未检测到局域网 IP</div>';
    } else {
      lanList.innerHTML = ips
        .map((ip) => {
          const url = `http://${ip}:${port}`;
          return `<div class="lan-item"><span>${url}</span><button type="button" class="chip" data-copy="${url}">复制</button></div>`;
        })
        .join('');
      lanList.querySelectorAll('[data-copy]').forEach((btn) => {
        btn.addEventListener('click', () => {
          navigator.clipboard?.writeText(btn.dataset.copy);
          showToast('已复制手机访问地址');
        });
      });
    }
    await checkOllamaStatus();
    $('settingsModal').classList.remove('hidden');
  } catch (e) {
    showToast(`加载设置失败：${e.message}`);
  }
}

async function openDigestModal() {
  $('digestModal').classList.remove('hidden');
  try {
    const [digest, logsData] = await Promise.all([
      api('/api/reminder/digest'),
      api('/api/reminder/logs'),
    ]);
    $('digestContent').textContent = `${digest.title}\n\n${digest.body}`;
    const logs = logsData.logs || [];
    $('reminderLogs').innerHTML = logs.length
      ? logs
          .map(
            (l) => `
          <div class="log-item">
            <div class="log-time">${escapeHtml(l.sent_at.replace('T', ' '))} · 通道：${escapeHtml(l.channel)} · ${l.success ? '成功' : '失败'}</div>
            <div>${escapeHtml(l.summary)}</div>
          </div>
        `
          )
          .join('')
      : '<div style="font-size:13px;color:#9ca3af">暂无提醒记录</div>';
  } catch (e) {
    $('digestContent').textContent = `加载失败：${e.message}`;
  }
}

function bindEvents() {
  document.querySelectorAll('.quick-date-chips .chip').forEach((chip) => {
    chip.addEventListener('click', () => setQuickDeadline(chip.dataset.quick));
  });

  $('btnAIComplete').addEventListener('click', handleAIComplete);
  $('btnQuickAdd').addEventListener('click', handleQuickAdd);
  $('btnConfirmAIAdd').addEventListener('click', handleConfirmAIAdd);
  $('btnClosePreview').addEventListener('click', () => $('aiPreview').classList.add('hidden'));

  $('rawInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') handleAIComplete();
  });

  document.querySelectorAll('.tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('.tab').forEach((t) => t.classList.remove('active'));
      tab.classList.add('active');
      state.activeTab = tab.dataset.tab;
      renderTaskList();
    });
  });

  // Detail modal events
  $('btnCloseDetail').addEventListener('click', () => $('detailModal').classList.add('hidden'));
  $('btnAddSubtask').addEventListener('click', () => {
    const text = $('newSubtaskInput').value.trim();
    if (!text || !state.currentTask) return;
    state.currentTask.subtasks.push({ text, done: false });
    $('newSubtaskInput').value = '';
    renderDetailSubtasks();
  });

  $('btnSaveDetail').addEventListener('click', async () => {
    if (!state.currentTask) return;
    await api(`/api/tasks/${state.currentTask.id}`, {
      method: 'PATCH',
      body: JSON.stringify({
        title: $('detailTitle').value.trim(),
        deadline: $('detailDeadline').value,
        category: $('detailCategory').value.trim() || '日常',
        description: $('detailDesc').value.trim(),
        subtasks: state.currentTask.subtasks,
      }),
    });
    $('detailModal').classList.add('hidden');
    showToast('✅ 已保存修改');
    await loadTasks();
  });

  $('btnToggleDone').addEventListener('click', async () => {
    if (!state.currentTask) return;
    await toggleTaskDone(state.currentTask.id);
    $('detailModal').classList.add('hidden');
  });

  $('btnDeleteTask').addEventListener('click', async () => {
    if (!state.currentTask) return;
    if (!confirm('确定要删除这个任务吗？')) return;
    await api(`/api/tasks/${state.currentTask.id}`, { method: 'DELETE' });
    $('detailModal').classList.add('hidden');
    showToast('已删除任务');
    await loadTasks();
  });

  // Settings & Digest modals
  $('setAiProvider').addEventListener('change', syncProviderUI);
  document.querySelectorAll('#apiPresetChips .chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      $('setApiBaseUrl').value = chip.dataset.url;
      $('setApiModel').value = chip.dataset.model;
      showToast(`已切换为 ${chip.textContent} 配置，填入 API Key 即可`);
    });
  });

  $('btnAddReminderTime').addEventListener('click', () => {
    const val = $('newReminderTimeInput').value.trim();
    if (!val) return;
    if (!state.reminderTimes.includes(val)) {
      state.reminderTimes.push(val);
      state.reminderTimes.sort();
      renderReminderTimeChips();
    } else {
      showToast(`${val} 已在提醒列表中`);
    }
  });

  $('btnResetDefaultTimes').addEventListener('click', () => {
    state.reminderTimes = ['09:00', '12:00', '18:00'];
    renderReminderTimeChips();
    showToast('已恢复默认 09:00 / 12:00 / 18:00');
  });

  document.querySelectorAll('#emailPresetChips .chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      $('setEmailHost').value = chip.dataset.host;
      $('setEmailPort').value = chip.dataset.port;
      showToast(`已填入 ${chip.textContent} SMTP 配置`);
    });
  });

  $('btnSettings').addEventListener('click', openSettingsModal);
  $('btnCloseSettings').addEventListener('click', () => $('settingsModal').classList.add('hidden'));
  async function persistSettingsFromForm() {
    await api('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({
        ai_provider: $('setAiProvider').value,
        api_base_url: $('setApiBaseUrl').value.trim(),
        api_key: $('setApiKey').value.trim(),
        api_model: $('setApiModel').value.trim(),
        ollama_url: $('setOllamaUrl').value.trim(),
        ollama_model: $('setOllamaModel').value.trim(),
        reminder_enabled: $('setReminderEnabled').value,
        reminder_time: state.reminderTimes.join(','),
        ntfy_topic: $('setNtfyTopic').value.trim(),
        webhook_url: $('setWebhookUrl').value.trim(),
        wecom_webhook_url: $('setWecomWebhook').value.trim(),
        email_resend_key: $('setEmailResendKey').value.trim(),
        email_smtp_host: $('setEmailHost').value.trim(),
        email_smtp_port: $('setEmailPort').value.trim(),
        email_user: $('setEmailUser').value.trim(),
        email_pass: $('setEmailPass').value.trim(),
        email_to: $('setEmailTo').value.trim(),
        click_cooldown_minutes: $('setCooldown').value,
      }),
    });
  }

  $('btnSaveSettings').addEventListener('click', async () => {
    await persistSettingsFromForm();
    $('settingsModal').classList.add('hidden');
    showToast('✅ 设置已保存');
    await checkOllamaStatus();
  });

  $('btnTestReminder').addEventListener('click', async () => {
    const btn = $('btnTestReminder');
    btn.disabled = true;
    btn.textContent = '保存并发送中...';
    try {
      await persistSettingsFromForm();
      const res = await api('/api/reminder/test', { method: 'POST' });
      const ch = (res.channels || [])
        .map((c) => `${c.channel}:${c.success ? '成功' : '失败(' + (c.detail || '') + ')'}`)
        .join('，');
      showToast(`🔔 测试提醒已触发（${ch}）`, 4000);
    } catch (e) {
      showToast(`发送失败：${e.message}`, 4000);
    } finally {
      btn.disabled = false;
      btn.textContent = '立即发送一次测试提醒';
    }
  });

  $('btnDailyDigest').addEventListener('click', openDigestModal);
  $('btnCloseDigest').addEventListener('click', () => $('digestModal').classList.add('hidden'));

  // Exchange Rate modal events
  $('btnExchange')?.addEventListener('click', openExchangeModal);
  $('btnCloseExchange')?.addEventListener('click', () => $('exchangeModal')?.classList.add('hidden'));
  $('btnRefreshRates')?.addEventListener('click', () => loadExchangeRates(true));
  $('fxFromSelect').addEventListener('change', () => {
    state.fx.from = $('fxFromSelect').value;
    updateFxCalculation();
  });
  $('fxToSelect').addEventListener('change', () => {
    state.fx.to = $('fxToSelect').value;
    updateFxCalculation();
  });
  $('btnSwapCurrency').addEventListener('click', () => {
    const tmp = state.fx.from;
    state.fx.from = state.fx.to;
    state.fx.to = tmp;
    $('fxFromSelect').value = state.fx.from;
    $('fxToSelect').value = state.fx.to;
    updateFxCalculation();
  });
  $('fxAmountInput').addEventListener('input', updateFxCalculation);
  $('fxSearchInput').addEventListener('input', () => {
    populateCurrencySelects($('fxSearchInput').value.trim());
  });
  document.querySelectorAll('#fxQuickPairs .chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      state.fx.from = chip.dataset.from;
      state.fx.to = chip.dataset.to;
      $('fxSearchInput').value = '';
      populateCurrencySelects('');
      updateFxCalculation();
    });
  });

  // Close modals on backdrop click
  ['detailModal', 'settingsModal', 'digestModal', 'exchangeModal'].forEach((id) => {
    $(id).addEventListener('click', (e) => {
      if (e.target.id === id) $(id).classList.add('hidden');
    });
  });
}

function getCurrencyLabel(code) {
  const found = state.fx.currencies.find((c) => c.code === code);
  return found ? `${found.code} ${found.name}` : code;
}

function populateCurrencySelects(filterText = '') {
  const q = filterText.toLowerCase();
  const all = state.fx.currencies || [];
  let filtered = q
    ? all.filter((c) => c.code.toLowerCase().includes(q) || c.name.toLowerCase().includes(q))
    : all;
  if (!filtered.length) filtered = all;

  const ensureIncluded = (list, code) => {
    if (list.some((c) => c.code === code)) return list;
    const item = all.find((c) => c.code === code);
    return item ? [item, ...list] : list;
  };

  const fromList = ensureIncluded(filtered, state.fx.from);
  const toList = ensureIncluded(filtered, state.fx.to);

  const renderOpts = (list) =>
    list.map((c) => `<option value="${escapeHtml(c.code)}">${escapeHtml(c.code)} ${escapeHtml(c.name)}</option>`).join('');

  $('fxFromSelect').innerHTML = renderOpts(fromList);
  $('fxToSelect').innerHTML = renderOpts(toList);
  $('fxFromSelect').value = state.fx.from;
  $('fxToSelect').value = state.fx.to;
}

function formatRateNum(n) {
  if (!Number.isFinite(n)) return '--';
  if (n >= 100) return n.toFixed(2);
  if (n >= 1) return n.toFixed(4);
  return n.toFixed(6);
}

function updateFxCalculation() {
  const rates = state.fx.rates || {};
  const from = state.fx.from;
  const to = state.fx.to;
  const rFrom = Number(rates[from]);
  const rTo = Number(rates[to]);
  if (!rFrom || !rTo) {
    $('fxResultMain').textContent = '--';
    return;
  }

  const forward = rTo / rFrom;
  const reverse = rFrom / rTo;
  const amount = parseFloat($('fxAmountInput').value);
  const validAmt = Number.isFinite(amount) && amount >= 0 ? amount : 0;
  const converted = validAmt * forward;

  $('fxAmountLabel').textContent = `输入金额（${getCurrencyLabel(from)}）`;
  $('fxResultMain').textContent = `${converted.toLocaleString('zh-CN', { maximumFractionDigits: 4 })} ${to}`;
  $('fxRatioForward').textContent = `1 ${from} = ${formatRateNum(forward)} ${to}`;
  $('fxRatioReverse').textContent = `1 ${to} = ${formatRateNum(reverse)} ${from}`;
}

async function loadExchangeRates(forceRefresh = false) {
  const btn = $('btnRefreshRates');
  btn.disabled = true;
  btn.textContent = '更新中...';
  try {
    const data = await api(`/api/exchange/rates?refresh=${forceRefresh ? 'true' : 'false'}`);
    state.fx.loaded = true;
    state.fx.rates = data.rates || {};
    state.fx.currencies = data.currencies || [];
    state.fx.provider = data.provider || '';
    state.fx.updated_at = data.updated_at || '';

    const timeStr = (data.updated_at || '').replace('T', ' ').slice(0, 16);
    $('fxUpdatedText').textContent = `更新于 ${timeStr}（共 ${state.fx.currencies.length} 种货币）`;
    populateCurrencySelects($('fxSearchInput').value.trim());
    updateFxCalculation();
    if (forceRefresh) {
      showToast(data.warning || '💱 汇率已更新至最新');
    }
  } catch (e) {
    $('fxUpdatedText').textContent = `获取失败：${e.message}`;
    showToast(`汇率获取失败：${e.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '🔄 立即更新';
  }
}

async function openExchangeModal() {
  $('exchangeModal').classList.remove('hidden');
  if (!state.fx.loaded) {
    await loadExchangeRates(false);
  } else {
    updateFxCalculation();
  }
}

async function init() {
  setQuickDeadline('tomorrow');
  bindEvents();

  $('btnLoginSubmit')?.addEventListener('click', async () => {
    const pwd = $('loginPasswordInput').value.trim();
    if (!pwd) return;
    try {
      await api('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ password: pwd }),
      });
      $('loginModal').classList.add('hidden');
      showToast('🔓 解锁成功');
      loadTasks();
      checkOllamaStatus();
    } catch (e) {
      showToast(e.message || '口令错误');
    }
  });
  $('loginPasswordInput')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') $('btnLoginSubmit').click();
  });

  try {
    const auth = await api('/api/auth/status');
    if (auth.required && !auth.authenticated) {
      $('loginModal').classList.remove('hidden');
      return;
    }
  } catch {}

  loadTasks();
  checkOllamaStatus();

  // Keep mobile & PC synced automatically
  setInterval(loadTasks, 30000);
  window.addEventListener('focus', loadTasks);

  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
}

document.addEventListener('DOMContentLoaded', init);
