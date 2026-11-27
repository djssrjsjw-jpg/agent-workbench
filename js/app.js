/* ============================================================
   Agent 工作台 — 前端交互逻辑（API 驱动）
   所有数据均通过后端 /api/* 接口读写，不再使用静态演示数据。
   ============================================================ */
(function () {
  'use strict';

  /* ==================== 通用工具 ==================== */

  /** 轻量 API 封装：统一 JSON 处理、超时与错误提示 */
  async function api(method, url, body, timeoutMs = 180000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const resp = await fetch(url, {
        method,
        headers: body ? { 'Content-Type': 'application/json' } : undefined,
        body: body ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      });
      if (!resp.ok) {
        // 后端统一返回 {"detail": "错误信息"}，此处取出抛给调用方
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || `请求失败（${resp.status}）`);
      }
      return await resp.json();
    } catch (e) {
      // 区分超时 / 断网 / 业务错误，便于用户判断
      if (e.name === 'AbortError') throw new Error('等待超时，请稍后重试');
      if (e instanceof TypeError) throw new Error('无法连接后端服务，请确认 python run.py 正在运行');
      throw e;
    } finally {
      clearTimeout(timer);
    }
  }

  /** 顶部 Toast 提示，2.4s 自动消失 */
  function toast(message, isError = false) {
    let wrap = document.querySelector('.toast-wrap');
    if (!wrap) {
      wrap = document.createElement('div');
      wrap.className = 'toast-wrap';
      document.body.appendChild(wrap);
    }
    const item = document.createElement('div');
    item.className = 'toast' + (isError ? ' error' : '');
    item.textContent = message;
    wrap.appendChild(item);
    setTimeout(() => item.remove(), 2400);
  }

  /** HTML 转义，防止用户输入注入页面 */
  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, (c) =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])
    );
  }

  /** 复制代码块内容（供渲染出的复制按钮 onclick 调用） */
  window.copyCode = function (btn) {
    const pre = btn.parentElement.querySelector('pre');
    if (!pre || !navigator.clipboard) return;
    navigator.clipboard.writeText(pre.innerText).then(() => {
      const original = btn.innerHTML;
      btn.innerHTML = '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="#00b42a" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 8.5l3 3 7-7"/></svg>';
      setTimeout(() => (btn.innerHTML = original), 1500);
    });
  };

  /** 全局状态：当前会话与项目 */
  const state = { conversationId: null, projectId: null, projectName: '', taskFilter: 'all', sending: false, projects: [] };
  const $ = (id) => document.getElementById(id);

  /* ==================== 视图切换 ==================== */

  const views = { chat: $('view-chat'), tasks: $('view-tasks'), config: $('view-config') };

  /** 切换主视图（AI 对话 / 任务 / 配置），并按需拉取最新数据 */
  function switchView(name) {
    document.querySelectorAll('.nav-item').forEach((n) =>
      n.classList.toggle('active', n.dataset.view === name)
    );
    Object.keys(views).forEach((k) => views[k].classList.toggle('active', k === name));
    // 进入对应视图时拉取最新数据
    if (name === 'tasks') loadTasks();
    if (name === 'config') loadConfig();
  }
  document.querySelectorAll('.nav-item').forEach((item) =>
    item.addEventListener('click', () => switchView(item.dataset.view))
  );

  /* ==================== 配置模块 ==================== */

  /** 读取配置并填充表单；同时同步对话空状态的智能体介绍 */
  async function loadConfig() {
    try {
      const cfg = await api('GET', '/api/config');
      $('cfgName').value = cfg.name;
      $('cfgModel').value = cfg.model;
      $('cfgDuty').value = cfg.duty;
      $('cfgTokens').value = cfg.max_tokens;
      $('cfgPrompt').value = cfg.system_prompt;
      $('tempSlider').value = cfg.temperature;
      $('tempValue').textContent = Number(cfg.temperature).toFixed(1);
      document.querySelectorAll('[data-tool]').forEach((input) => {
        input.checked = !!cfg.tools[input.dataset.tool];
      });
      // 空状态介绍与配置联动
      $('agentTitle').textContent = cfg.name;
      $('crumbAgentName').textContent = cfg.name;
      $('agentDesc').textContent = cfg.duty;
      const enabled = Object.values(cfg.tools).filter(Boolean).length;
      $('agentMeta').textContent = `当前模型：${cfg.model} · 已启用 ${enabled} 项工具`;
      $('chatModel').value = cfg.model;
    } catch (e) {
      toast(e.message, true);
    }
  }

  /** 收集表单为配置对象 */
  function collectConfig() {
    const tools = {};
    document.querySelectorAll('[data-tool]').forEach((input) => {
      tools[input.dataset.tool] = input.checked;
    });
    return {
      name: $('cfgName').value.trim(),
      model: $('cfgModel').value,
      duty: $('cfgDuty').value.trim(),
      temperature: parseFloat($('tempSlider').value),
      max_tokens: parseInt($('cfgTokens').value, 10) || 4096,
      system_prompt: $('cfgPrompt').value.trim(),
      tools,
    };
  }

  // 保存配置：写入后端后回读，确保表单与空状态文案一致
  $('btnSaveConfig').addEventListener('click', async () => {
    try {
      await api('PUT', '/api/config', collectConfig());
      await loadConfig(); // 回读最新配置并同步空状态文案
      toast('配置已保存');
    } catch (e) {
      toast(e.message, true);
    }
  });

  // 测试模型：用当前表单参数（无需保存）真实调用一次模型，验证配置是否生效
  $('btnTestConfig').addEventListener('click', async () => {
    const btn = $('btnTestConfig');
    const original = btn.innerHTML;
    btn.disabled = true;
    btn.textContent = '测试中…';
    try {
      const result = await api('POST', '/api/config/test', collectConfig());
      $('testSection').style.display = 'block';
      $('testMeta').textContent =
        `模型 ${result.model} · 温度 ${result.temperature} · 最大 Tokens ${result.max_tokens}` +
        ` · 启用工具 ${result.tools.length} 项 · 耗时 ${result.ms} ms`;
      $('testBody').innerHTML = renderMarkdown(result.reply);
      $('testSection').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } catch (e) {
      toast(e.message, true);
    } finally {
      btn.disabled = false;
      btn.innerHTML = original;
    }
  });

  // 恢复默认配置：调用后端重置后重新读取表单
  $('btnResetConfig').addEventListener('click', async () => {
    try {
      await api('POST', '/api/config/reset');
      await loadConfig();
      toast('已恢复默认配置');
    } catch (e) {
      toast(e.message, true);
    }
  });

  // 温度滑块实时更新数值显示
  $('tempSlider').addEventListener('input', () => {
    $('tempValue').textContent = parseFloat($('tempSlider').value).toFixed(1);
  });

  /** 加载模型列表，填充配置页与对话输入区两个下拉框 */
  async function loadModels() {
    try {
      const { models } = await api('GET', '/api/models');
      for (const select of [$('cfgModel'), $('chatModel')]) {
        select.innerHTML = models.map((m) => `<option>${escapeHtml(m)}</option>`).join('');
      }
    } catch (e) {
      toast(e.message, true);
    }
  }

  /* ==================== 对话模块 ==================== */

  /** 极简 Markdown 渲染：代码块 / 标题 / 列表 / 粗体 / 行内代码 / 段落 */
  function renderMarkdown(src) {
    const codeBlocks = [];
    // 1. 先抽出 ``` 代码块，用占位符替换，避免内部文本被二次处理
    let text = String(src || '').replace(/```[a-zA-Z]*\n([\s\S]*?)```/g, (_, code) => {
      const html = `<div class="code-block">
        <button class="copy-btn" title="复制" onclick="copyCode(this)">
          <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="5" y="5" width="8" height="8" rx="1.5"/><path d="M3 11V3.5A1.5 1.5 0 0 1 4.5 2H10"/></svg>
        </button><pre>${escapeHtml(code.replace(/\s+$/, ''))}</pre></div>`;
      return `\u0000C${codeBlocks.push(html) - 1}\u0000`;
    });

    // 2. 转义后处理行内语法
    text = escapeHtml(text)
      .replace(/^#{1,6}\s+(.+)$/gm, '<h4 class="md-h">$1</h4>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/`([^`\n]+)`/g, '<code class="md-code">$1</code>')
      .replace(/(?:^[-*]\s+.+$\n?)+/gm, (block) => {
        const items = block
          .trim()
          .split('\n')
          .map((line) => `<li>${line.replace(/^[-*]\s+/, '')}</li>`)
          .join('');
        return `<ul class="md-ul">${items}</ul>`;
      });

    // 3. 段落：空行分隔，块级标签不再包 <p>
    text = text
      .split(/\n{2,}/)
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) =>
        /^<(\/)?(h4|ul|div)/.test(part) ? part : `<p>${part.replace(/\n/g, '<br>')}</p>`
      )
      .join('');

    // 4. 还原代码块
    return text.replace(/\u0000C(\d+)\u0000/g, (_, i) => codeBlocks[Number(i)]);
  }

  /** 渲染一条助手回答：直接展示模型原文，可在此基础上新建分支 */
  function renderAnswer(answer, id) {
    // 兼容旧数据：历史消息只有 conclusion 字段
    const content = answer && (answer.content || answer.conclusion) ? answer.content || answer.conclusion : '';
    const actions = id
      ? `<div class="msg-actions">
           <button class="msg-btn msg-branch" data-msg-id="${id}" title="以此处为起点新建分支">
             <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="4.5" cy="3.5" r="1.5"/><circle cx="4.5" cy="12.5" r="1.5"/><circle cx="11.5" cy="8" r="1.5"/><path d="M4.5 5v5.5M6 8h4"/></svg>
             分支
           </button>
         </div>`
      : '';
    return `<div class="msg"><div class="answer">${renderMarkdown(content)}</div>${actions}</div>`;
  }

  /** 切换到对话态展示 */
  function showConversation(title) {
    $('chatEmpty').style.display = 'none';
    $('chatConv').style.display = 'block';
    if (title) $('chatCrumbTail').textContent = title;
    if (state.projectName) {
      $('projectChip').style.display = 'inline-flex';
      $('projectChipText').textContent = '项目：' + state.projectName;
    }
  }

  /** 滚动对话区到底部 */
  function scrollToBottom() {
    const scroll = document.querySelector('#view-chat .chat-scroll');
    scroll.scrollTop = scroll.scrollHeight;
  }

  /** 重置为「新对话」空状态（仅前端状态，发送时由后端自动建会话） */
  function resetToEmpty() {
    state.conversationId = null;
    state.projectId = null;
    state.projectName = '';
    $('chatConv').style.display = 'none';
    $('chatConv').innerHTML = '';
    $('chatEmpty').style.display = 'block';
    $('chatCrumbTail').textContent = '新对话';
    $('projectChip').style.display = 'none';
    $('chatInput').value = '';
    syncSendState();
    loadBranchBar(); // 空状态下隐藏分支条
  }

  /** 流式对话：解析 SSE 事件（meta / delta / done / error） */
  async function streamChat(payload, onMeta, onDelta, onDone) {
    const resp = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `请求失败（${resp.status}）`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      // 按空行切分 SSE 事件
      let idx;
      while ((idx = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        const line = frame.split('\n').find((l) => l.startsWith('data:'));
        if (!line) continue;
        const evt = JSON.parse(line.slice(5).trim());
        if (evt.type === 'meta') onMeta(evt);
        else if (evt.type === 'delta') onDelta(evt.content);
        else if (evt.type === 'done') onDone && onDone(evt);
        else if (evt.type === 'error') throw new Error(evt.message);
      }
    }
  }

  /** 渲染一条用户消息气泡；id 存在时附带「分支 / 回溯」操作 */
  function renderUserMessage(text, id, htmlId) {
    const actions = id
      ? `<div class="msg-actions">
           <button class="msg-btn msg-branch" data-msg-id="${id}" title="以此处为起点新建分支">
             <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="4.5" cy="3.5" r="1.5"/><circle cx="4.5" cy="12.5" r="1.5"/><circle cx="11.5" cy="8" r="1.5"/><path d="M4.5 5v5.5M6 8h4"/></svg>
             分支
           </button>
           <button class="msg-btn msg-rollback" data-msg-id="${id}" title="回溯到该检查点">
             <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 8a4.5 4.5 0 1 0 1.8-3.6"/><path d="M3 3.5V6h2.5"/></svg>
             回溯
           </button>
         </div>`
      : '';
    return `<div class="msg--user"${htmlId ? ` id="${htmlId}"` : ''} data-msg-id="${id || ''}">
      ${actions}
      <div class="msg--user__bubble">${escapeHtml(text)}</div>
    </div>`;
  }

  /** 渲染整个会话线程（用户气泡 + 模型回答） */
  function renderThread(detail) {
    $('chatConv').innerHTML = '';
    (detail.messages || []).forEach((m) => {
      if (m.role === 'user') {
        $('chatConv').insertAdjacentHTML('beforeend', renderUserMessage(m.content, m.id));
      } else if (m.answer) {
        $('chatConv').insertAdjacentHTML('beforeend', renderAnswer(m.answer, m.id));
      }
    });
  }

  /** 请求失败时在对话流中插入可见的错误块 */
  function renderError(message) {
    return `<div class="msg"><div class="answer-error">请求失败：${escapeHtml(message)}</div></div>`;
  }

  /** 同步发送按钮状态：输入为空或正在发送时禁用 */
  function syncSendState() {
    $('btnSend').disabled = state.sending || !$('chatInput').value.trim();
  }

  /** 发送消息：立即回显用户气泡，随后流式追加模型输出 */
  async function sendMessage(presetText) {
    const text = (presetText || $('chatInput').value).trim();
    if (!text) {
      $('chatInput').focus();
      return;
    }
    if (state.sending) return; // 发送中忽略重复提交
    state.sending = true;
    syncSendState();

    // 1. 立即渲染用户消息与等待提示
    $('chatConv').insertAdjacentHTML('beforeend', renderUserMessage(text, null, 'liveUser'));
    $('chatConv').insertAdjacentHTML(
      'beforeend',
      '<div class="msg" id="typingMsg"><div class="typing"><i></i><i></i><i></i><span class="typing__text">正在连接模型…</span></div></div>'
    );
    showConversation($('chatCrumbTail').textContent === '新对话' ? text.slice(0, 22) : $('chatCrumbTail').textContent);
    $('chatInput').value = '';
    scrollToBottom();

    let answerEl = null;
    let full = '';
    let lastPaint = 0;
    // 节流重绘：最多每 100ms 渲染一次 Markdown，避免长回答频繁重排
    const paint = (force) => {
      if (!answerEl) {
        const typing = $('typingMsg');
        if (!typing) return;
        typing.outerHTML = '<div class="msg" id="liveAnswer"><div class="answer"></div></div>';
        answerEl = document.querySelector('#liveAnswer .answer');
      }
      const now = Date.now();
      if (!force && now - lastPaint < 100) return;
      lastPaint = now;
      answerEl.innerHTML = renderMarkdown(full);
      scrollToBottom();
    };

    // 首字节迟迟未到时的提示，避免误以为卡死
    const slowTimer = setTimeout(() => {
      const tip = document.querySelector('#typingMsg .typing__text');
      if (tip) tip.textContent = '模型生成中，通常需要 10~30 秒…';
    }, 3000);

    try {
      await streamChat(
        {
          message: text,
          conversation_id: state.conversationId,
          project_id: state.projectId,
          model: $('chatModel').value, // 使用输入区选中的真实模型
        },
        (meta) => {
          // meta 事件在服务端建会话后立即到达，先更新会话状态与标题
          state.conversationId = meta.conversation_id;
          showConversation(meta.title);
          // 用真实消息 id 替换本地占位气泡，使其成为可回溯的检查点
          const liveUser = $('liveUser');
          if (liveUser && meta.user_message_id) {
            liveUser.outerHTML = renderUserMessage(text, meta.user_message_id);
          }
        },
        (delta) => {
          full += delta;
          paint(false);
        },
        (done) => {
          // 生成结束后用带消息 id 的正式结构替换，使该回答也能作为分支起点
          paint(true);
          const live = $('liveAnswer');
          if (live && done.assistant_message_id) {
            live.outerHTML = renderAnswer({ content: full }, done.assistant_message_id);
          }
        }
      );
      if (!full.trim()) throw new Error('模型返回为空，请重试');
      const live = $('liveAnswer');
      if (live) live.removeAttribute('id'); // 未拿到 id 时转为普通历史消息
      loadProjects(); // 刷新侧栏项目会话标题
      loadBranchBar();
      loadHistory();  // 新会话立即出现在历史对话中
    } catch (e) {
      const typing = $('typingMsg');
      if (typing) typing.remove();
      const live = $('liveAnswer');
      if (live) live.remove();
      $('chatConv').insertAdjacentHTML('beforeend', renderError(e.message));
      scrollToBottom();
      toast(e.message, true);
    } finally {
      clearTimeout(slowTimer);
      state.sending = false;
      syncSendState();
    }
  }

  $('btnSend').addEventListener('click', () => sendMessage());

  // 输入内容变化时同步按钮可用状态（空内容置灰，点击无效也有明确视觉反馈）
  $('chatInput').addEventListener('input', syncSendState);

  // 输入框键盘操作：Enter 发送，Shift+Enter 换行
  $('chatInput').addEventListener('keydown', (e) => {
    // 中文输入法选词回车（isComposing / keyCode 229）不触发发送，避免误发
    if (e.isComposing || e.keyCode === 229) return;
    // Enter 发送；Shift + Enter 换行
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  });

  /** 通用二次确认弹窗，返回 Promise<boolean> */
  function askConfirm(text) {
    return new Promise((resolve) => {
      $('confirmText').textContent = text;
      $('confirmModal').hidden = false;

      const finish = (ok) => {
        $('confirmModal').hidden = true;
        $('confirmModal').onclick = null;
        $('btnConfirmOk').onclick = null;
        resolve(ok);
      };
      // 点遮罩或「取消」返回 false，「确认回溯」返回 true
      $('confirmModal').onclick = (e) => {
        if (e.target.hasAttribute('data-close')) finish(false);
      };
      $('btnConfirmOk').onclick = () => finish(true);
    });
  }

  /* ==================== 对话分支 ==================== */

  /** 加载分支切换条：同族会话（主会话 + 各分支），仅一条时不显示 */
  async function loadBranchBar() {
    const bar = $('branchBar');
    if (!state.conversationId) {
      bar.style.display = 'none';
      bar.innerHTML = '';
      return;
    }
    try {
      const data = await api('GET', `/api/conversations/${state.conversationId}/branches`);
      if (!data.items || data.items.length <= 1) {
        bar.style.display = 'none';
        bar.innerHTML = '';
        return;
      }
      bar.innerHTML =
        '<span class="branch-bar__label">对话分支</span>' +
        data.items
          .map((it) => {
            const active = it.id === data.current ? ' active' : '';
            return `<button class="branch-chip${active}" data-conv-id="${it.id}"
                      title="${escapeHtml(it.title)}">${escapeHtml(it.title)}</button>`;
          })
          .join('');
      bar.style.display = 'flex';
    } catch (e) {
      // 分支信息加载失败不影响对话主流程
    }
  }

  /** 切换到同族的另一条会话（主会话或某个分支） */
  async function switchConversation(convId) {
    if (!convId || convId === state.conversationId) return;
    try {
      openConversation(await api('GET', `/api/conversations/${convId}`));
    } catch (e) {
      toast(e.message, true);
    }
  }

  /** 以指定消息为起点创建分支，并切换到新分支 */
  async function createBranch(messageId) {
    if (!state.conversationId) return;
    try {
      const detail = await api('POST', `/api/conversations/${state.conversationId}/branches`, {
        message_id: messageId,
      });
      openConversation(detail);
      toast(`已创建分支「${detail.conversation.title}」，与原会话互不影响`);
    } catch (e) {
      toast(e.message, true);
    }
  }

  // 分支切换条点击
  $('branchBar').addEventListener('click', (e) => {
    const chip = e.target.closest('.branch-chip');
    if (chip) switchConversation(Number(chip.dataset.convId));
  });

  // 消息操作：分支（从中新建会话） / 回溯（恢复检查点）
  $('chatConv').addEventListener('click', async (e) => {
    const branchBtn = e.target.closest('.msg-branch');
    if (branchBtn) {
      const forkId = Number(branchBtn.dataset.msgId);
      if (forkId) createBranch(forkId);
      return;
    }

    const btn = e.target.closest('.msg-rollback');
    if (!btn || !state.conversationId) return;
    const messageId = Number(btn.dataset.msgId);
    if (!messageId) return;

    const ok = await askConfirm('回溯到该检查点？其后的对话会被归档，并从当前会话中移除。');
    if (!ok) return;

    try {
      const detail = await api('POST', `/api/conversations/${state.conversationId}/rollback`, {
        message_id: messageId,
      });
      renderThread(detail);
      showConversation(detail.conversation.title);
      scrollToBottom();
      toast(`已回溯到该检查点（归档 ${detail.archived} 条消息）`);
      loadProjects();
      loadBranchBar();
      loadHistory();
    } catch (err) {
      toast(err.message, true);
    }
  });

  // 推荐任务卡片：填入问题并直接发送
  document.querySelectorAll('.rec-card').forEach((card) =>
    card.addEventListener('click', () => sendMessage(card.dataset.prompt))
  );

  // 新建对话：重置空状态
  $('btnNewChat').addEventListener('click', () => {
    switchView('chat');
    resetToEmpty();
  });

  // 清空对话：删除当前会话消息后重置
  $('btnClearChat').addEventListener('click', async () => {
    try {
      if (state.conversationId) {
        await api('DELETE', `/api/conversations/${state.conversationId}/messages`);
      }
      resetToEmpty();
      loadHistory();
      toast('对话已清空');
    } catch (e) {
      toast(e.message, true);
    }
  });

  /** 打开一个已存在的会话（项目 / 任务入口共用），渲染历史消息 */
  function openConversation(detail) {
    state.conversationId = detail.conversation.id;
    state.projectId = detail.conversation.project_id;
    renderThread(detail);
    const messages = detail.messages || [];
    if (messages.length) {
      showConversation(detail.conversation.title);
      scrollToBottom();
    } else {
      resetToEmpty();
      state.conversationId = detail.conversation.id; // 保留会话上下文
      state.projectId = detail.conversation.project_id;
      $('chatCrumbTail').textContent = detail.conversation.title;
    }
    switchView('chat');
    loadBranchBar(); // 同步分支切换条
    loadHistory();   // 同步历史对话高亮
  }

  /* ==================== 历史对话 ==================== */

  /** 加载侧栏历史对话列表（只含有消息的会话，最新在前） */
  async function loadHistory() {
    try {
      const { conversations } = await api('GET', '/api/conversations?limit=50');
      $('historyList').innerHTML = conversations.length
        ? conversations
            .map((c) => {
              const active = c.id === state.conversationId ? ' active' : '';
              const tag = c.parent_id ? '分支 · ' : '';
              const time = (c.last_at || c.created_at || '').slice(5, 16);
              return `<button class="history-item${active}" data-conv-id="${c.id}" title="${escapeHtml(c.title)}">
                <span class="history-item__title">${escapeHtml(c.title)}</span>
                <span class="history-item__meta">${tag}${escapeHtml(time)} · ${c.message_count} 条</span>
              </button>`;
            })
            .join('')
        : '<div class="history-empty">暂无历史对话</div>';
    } catch (e) {
      // 历史列表加载失败不影响主流程
    }
  }

  // 点击历史对话：恢复该会话的完整上下文
  $('historyList').addEventListener('click', (e) => {
    const item = e.target.closest('.history-item');
    if (!item) return;
    switchConversation(Number(item.dataset.convId));
  });

  /* ==================== 项目模块 ==================== */

  /** 侧栏项目列表渲染（keyword 非空时按名称过滤） */
  function renderProjects(keyword) {
    const kw = (keyword || '').trim().toLowerCase();
    const list = (state.projects || []).filter((p) => !kw || p.name.toLowerCase().includes(kw));
    $('projectList').innerHTML = list.length
      ? list
          .map(
            (p) => `
        <div class="project-item" data-id="${p.id}" data-name="${escapeHtml(p.name)}">
          <div class="project-item__row">
            <svg class="icon" style="width:13px;height:13px;color:var(--text-3)" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M2 3.5A1.5 1.5 0 0 1 3.5 2H7l1.5 2H12a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 12 14H4a2 2 0 0 1-2-2v-8.5z"/></svg>
            <span>${escapeHtml(p.name)}</span>
            <span class="badge">${p.count}</span>
          </div>
          ${p.last_title ? `<div class="project-sub">${escapeHtml(p.last_title)}</div>` : ''}
        </div>`
          )
          .join('')
      : '<div class="history-empty">暂无匹配项目</div>';
  }

  /** 加载侧栏项目列表 */
  async function loadProjects() {
    try {
      const { projects } = await api('GET', '/api/projects');
      state.projects = projects;
      renderProjects($('projectKeyword').value);
    } catch (e) {
      toast(e.message, true);
    }
  }

  // 项目搜索：输入即过滤侧栏项目列表
  $('projectKeyword').addEventListener('input', () => renderProjects($('projectKeyword').value));

  // 项目点击（事件委托）：定位并打开该项目最新会话
  $('projectList').addEventListener('click', async (e) => {
    const item = e.target.closest('.project-item');
    if (!item) return;
    try {
      state.projectName = item.dataset.name;
      const detail = await api('POST', '/api/conversations/resolve', {
        project_id: Number(item.dataset.id),
      });
      openConversation(detail);
    } catch (err) {
      toast(err.message, true);
    }
  });

  /** 读取项目输入框内容，为空时给出提示 */
  function projectInputName() {
    const name = $('projectKeyword').value.trim();
    if (!name) toast('请先输入项目名称', true);
    return name;
  }

  // 创建项目：名称取自搜索框输入，成功后清空输入并刷新列表
  $('btnCreateProject').addEventListener('click', async () => {
    const name = projectInputName();
    if (!name) return;
    try {
      await api('POST', '/api/projects', { name });
      $('projectKeyword').value = '';
      await loadProjects();
      toast(`项目「${name}」创建成功`);
    } catch (e) {
      toast(e.message, true);
    }
  });

  // 项目列表折叠 / 展开
  let projectCollapsed = false;
  $('projectToggle').addEventListener('click', () => {
    projectCollapsed = !projectCollapsed;
    $('projectList').style.display = projectCollapsed ? 'none' : '';
  });

  /* ==================== 任务模块 ==================== */

  // 状态与优先级的展示映射
  const STATUS_MAP = {
    doing: { text: '进行中', cls: 's-doing' },
    paused: { text: '已中止', cls: 's-paused' },
    todo: { text: '待处理', cls: 's-todo' },
    done: { text: '已完成', cls: 's-done' },
  };
  const PRIORITY_MAP = { 高: 'p-high', 中: 'p-mid', 低: 'p-low' };

  /** 加载任务列表与统计（支持状态筛选 + 名称搜索） */
  async function loadTasks() {
    try {
      const keyword = $('taskSearch').value.trim();
      const { stats, tasks } = await api(
        'GET',
        `/api/tasks?status=${state.taskFilter}&keyword=${encodeURIComponent(keyword)}`
      );
      // 统计卡片、Tab 计数、侧栏角标
      for (const [key, id] of [['all', 'All'], ['doing', 'Doing'], ['todo', 'Todo'], ['done', 'Done']]) {
        $('stat' + id).textContent = stats[key];
        $('cnt' + id).textContent = stats[key];
      }
      $('taskBadge').textContent = stats.all;
      // 任务行渲染
      $('taskTbody').innerHTML = tasks.length
        ? tasks
            .map(
              (t) => `
        <tr>
          <td class="task-name">${escapeHtml(t.name)}${
                t.total ? `<span class="task-progress">${t.done_steps}/${t.total}</span>` : ''
              }</td>
          <td>${escapeHtml(t.project)}</td>
          <td><span class="priority-tag ${PRIORITY_MAP[t.priority] || 'p-mid'}">${escapeHtml(t.priority)}</span></td>
          <td><span class="status ${(STATUS_MAP[t.status] || STATUS_MAP.todo).cls}"><span class="status__dot"></span>${(STATUS_MAP[t.status] || STATUS_MAP.todo).text}</span></td>
          <td>${escapeHtml(t.updated_at)}</td>
          <td class="task-actions">
            <a class="action-link" href="#" data-detail-id="${t.id}">任务详情</a>
            <a class="action-link" href="#" data-id="${t.id}" data-name="${escapeHtml(t.name)}">进入对话
            <svg class="icon" style="width:12px;height:12px" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3h7v7M13 3L6.5 9.5 4 7l-2 2 4.5 4.5L13 6"/></svg>
          </a></td>
        </tr>`
            )
            .join('')
        : '<tr><td colspan="6" class="task-empty">暂无符合条件的任务</td></tr>';
    } catch (e) {
      toast(e.message, true);
    }
  }

  // 状态筛选 Tab
  document.querySelectorAll('#taskTabs .tab').forEach((tab) =>
    tab.addEventListener('click', () => {
      document.querySelectorAll('#taskTabs .tab').forEach((t) => t.classList.remove('active'));
      tab.classList.add('active');
      state.taskFilter = tab.dataset.filter;
      loadTasks();
    })
  );
  // 名称搜索（输入即查）
  $('taskSearch').addEventListener('input', loadTasks);

  // 任务行操作：任务详情（步骤/进度/回溯） 或 进入对话
  $('taskTbody').addEventListener('click', async (e) => {
    const link = e.target.closest('.action-link');
    if (!link) return;
    e.preventDefault();

    // 任务详情抽屉
    if (link.dataset.detailId) {
      openTaskDrawer(Number(link.dataset.detailId));
      return;
    }

    try {
      const detail = await api('POST', '/api/conversations/resolve', {
        task_id: Number(link.dataset.id),
      });
      openConversation(detail);
      // 首次进入该任务时，自动以任务名作为首条消息
      if (!detail.messages.length) sendMessage(link.dataset.name);
    } catch (err) {
      toast(err.message, true);
    }
  });

  /* ==================== 任务详情：长任务检查点 / 回溯 ==================== */

  let currentTaskId = null;
  let taskPollTimer = null;

  /** 打开任务详情抽屉并开始加载 */
  function openTaskDrawer(taskId) {
    currentTaskId = taskId;
    $('taskDrawer').hidden = false;
    loadTaskDetail();
  }

  /** 关闭任务详情抽屉并停止轮询 */
  function closeTaskDrawer() {
    $('taskDrawer').hidden = true;
    clearTimeout(taskPollTimer);
    taskPollTimer = null;
  }

  /** 步骤状态图标 */
  function stepIcon(status) {
    if (status === 'done') return '<span class="step-dot step-dot--done">✓</span>';
    if (status === 'running') return '<span class="step-dot step-dot--running"></span>';
    if (status === 'failed') return '<span class="step-dot step-dot--failed">!</span>';
    return '<span class="step-dot"></span>';
  }

  /** 拉取任务详情并渲染；执行中自动轮询刷新 */
  async function loadTaskDetail() {
    if (!currentTaskId) return;
    try {
      const task = await api('GET', `/api/tasks/${currentTaskId}`);
      const total = task.total || task.steps.length;
      const done = task.done_steps || 0;
      const st = STATUS_MAP[task.status] || STATUS_MAP.todo;

      $('taskDrawerTitle').textContent = task.name;
      $('taskDrawerMeta').innerHTML =
        `<span class="status ${st.cls}"><span class="status__dot"></span>${st.text}</span>` +
        `<span class="drawer__meta-item">优先级 ${escapeHtml(task.priority)}</span>` +
        `<span class="drawer__meta-item">所属项目 ${escapeHtml(task.project)}</span>`;
      $('taskProgressBar').style.width = total ? `${Math.round((done / total) * 100)}%` : '0%';
      $('taskProgressText').textContent = `${done}/${total} 步已完成`;

      // 步骤列表：已完成的步骤提供「回溯到此」
      $('taskSteps').innerHTML = task.steps.length
        ? task.steps
            .map(
              (s) => `
          <div class="task-step ${s.status}">
            ${stepIcon(s.status)}
            <div class="task-step__body">
              <div class="task-step__head">
                <span class="task-step__title">${s.seq}. ${escapeHtml(s.title)}</span>
                ${s.status === 'done' ? `<button class="msg-btn" data-rollback-step="${s.id}">回溯到此</button>` : ''}
              </div>
              ${s.result ? `<div class="task-step__result">${escapeHtml(s.result)}</div>` : ''}
            </div>
          </div>`
            )
            .join('')
        : '<div class="task-step-empty">还没有执行计划，点击上方「生成执行计划」由模型拆解步骤。</div>';

      // 按钮状态：执行中禁用，未完成时显示「继续执行」
      const running = task.status === 'doing';
      $('btnRunTask').disabled = running;
      $('btnRunTask').textContent = done > 0 && !running ? '继续执行' : '开始执行';
      $('btnStopTask').disabled = !running;
      $('btnPlanTask').disabled = running;

      // 执行中每 1 秒轮询一次，实时显示进度
      clearTimeout(taskPollTimer);
      if (running) taskPollTimer = setTimeout(loadTaskDetail, 1000);
    } catch (e) {
      toast(e.message, true);
      closeTaskDrawer();
    }
  }

  // 关闭抽屉
  $('taskDrawer').addEventListener('click', (e) => {
    if (e.target.hasAttribute('data-close')) closeTaskDrawer();
  });

  // 生成执行计划
  $('btnPlanTask').addEventListener('click', async () => {
    if (!currentTaskId) return;
    $('btnPlanTask').disabled = true;
    $('btnPlanTask').textContent = '拆解中…';
    try {
      await api('POST', `/api/tasks/${currentTaskId}/plan`);
      toast('执行计划已生成');
      await loadTasks();
    } catch (e) {
      toast(e.message, true);
    } finally {
      $('btnPlanTask').textContent = '生成执行计划';
      $('btnPlanTask').disabled = false;
      loadTaskDetail();
    }
  });

  // 开始 / 继续执行
  $('btnRunTask').addEventListener('click', async () => {
    if (!currentTaskId) return;
    try {
      await api('POST', `/api/tasks/${currentTaskId}/run`);
      toast('已开始执行，每完成一步都会保存进度');
      loadTaskDetail();
      loadTasks();
    } catch (e) {
      toast(e.message, true);
    }
  });

  // 中止执行：已完成步骤保留
  $('btnStopTask').addEventListener('click', async () => {
    if (!currentTaskId) return;
    try {
      await api('POST', `/api/tasks/${currentTaskId}/stop`);
      toast('已中止，已完成步骤已保留');
      loadTaskDetail();
      loadTasks();
    } catch (e) {
      toast(e.message, true);
    }
  });

  // 回溯到某个已完成步骤
  $('taskSteps').addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-rollback-step]');
    if (!btn || !currentTaskId) return;
    const ok = await askConfirm('回溯到该步骤？其后的步骤会被重置为待执行，已完成步骤与结果保留。');
    if (!ok) return;
    try {
      await api('POST', `/api/tasks/${currentTaskId}/rollback`, {
        step_id: Number(btn.dataset.rollbackStep),
      });
      toast('已回溯到该步骤，可点击「继续执行」从此处继续');
      loadTaskDetail();
      loadTasks();
    } catch (err) {
      toast(err.message, true);
    }
  });

  /* ==================== 新建任务弹窗 ==================== */

  /** 打开弹窗并重置表单 */
  function openTaskModal() {
    $('taskNameInput').value = '';
    $('taskPriority').value = '中';
    $('taskProject').value = '默认工作区';
    $('taskModal').hidden = false;
    $('taskNameInput').focus();
  }

  /** 关闭新建任务弹窗 */
  function closeTaskModal() {
    $('taskModal').hidden = true;
  }

  $('btnNewTask').addEventListener('click', openTaskModal);

  // 点击遮罩或「取消」关闭；Esc 也可关闭
  $('taskModal').addEventListener('click', (e) => {
    if (e.target.hasAttribute('data-close')) closeTaskModal();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !$('taskModal').hidden) closeTaskModal();
  });

  // 确认创建任务：校验名称后提交，成功后刷新列表
  $('btnCreateTaskConfirm').addEventListener('click', async () => {
    const name = $('taskNameInput').value.trim();
    if (!name) {
      toast('请输入任务名称', true);
      return;
    }
    try {
      await api('POST', '/api/tasks', {
        name,
        priority: $('taskPriority').value,
        project: $('taskProject').value.trim() || '默认工作区',
      });
      closeTaskModal();
      await loadTasks();
      toast('任务已创建');
    } catch (e) {
      toast(e.message, true);
    }
  });

  /* ==================== 初始化 ==================== */

  /** 页面启动：同步按钮状态，依次加载模型、配置、项目与历史对话 */
  (async function init() {
    syncSendState();      // 初始空输入时发送按钮置灰
    await loadModels();   // 先填充模型下拉，再由配置设置选中项
    await loadConfig();   // 加载配置并同步空状态介绍
    await loadProjects(); // 加载侧栏项目
    await loadHistory();  // 加载侧栏历史对话
  })();
})();
