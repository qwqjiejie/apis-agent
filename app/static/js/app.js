const { createApp, ref, computed, nextTick, onMounted, onBeforeUnmount, watch } = Vue;

createApp({
    setup() {
        // ===== 配置和常量 =====
        const backendUrl = ref(APP_CONFIG.backendUrl);
        const connectionError = ref(null);
        const agents = ref(APP_CONSTANTS.AGENTS);
        const { STREAM_TYPES, SUPPORTED_FILE_TYPES } = APP_CONSTANTS;

        // ===== 认证状态 =====
        const authReady = ref(false);
        const isAuthenticated = ref(false);
        const authUser = ref(null);
        const authMode = ref('login');
        const authForm = ref({ username: '', password: '', confirmPassword: '' });
        const authError = ref('');
        const authLoading = ref(false);
        const showPassword = ref(false);

        // ===== 状态 =====
        const selectedAgent = ref('chat');
        const chatList = ref([]);
        const currentChatId = ref(null);
        const inputMessage = ref('');
        const selectedFile = ref(null);
        const uploadedFileId = ref(null);
        const isUploading = ref(false);
        const isDragOver = ref(false);
        const isSending = ref(false);
        const currentRecommendMsgId = ref(null);

        // ===== RAG 测评状态 =====
        const workspaceMode = ref('chat');
        const evaluationRuns = ref([]);
        const evaluationLoading = ref(false);
        const evaluationMetadata = ref(null);
        const selectedEvaluation = ref(null);
        const showEvaluationCreate = ref(false);
        const evaluationCreating = ref(false);
        const evaluationCreateError = ref('');
        const evaluationDatasetFile = ref(null);
        const evaluationDatasetPreview = ref(null);
        const evaluationDatasetPayload = ref(null);
        const evaluationCreateForm = ref({ name: '', threshold: 0.7 });
        let evaluationPollTimer = null;

        // Toast 通知状态
        const toast = ref({ visible: false, message: '', type: 'error' });
        let toastTimer = null;

        const showToast = (message, type = 'error') => {
            if (toastTimer) clearTimeout(toastTimer);
            toast.value = { visible: true, message, type };
            toastTimer = setTimeout(() => { toast.value.visible = false; }, 3000);
        };

        const hideToast = () => {
            if (toastTimer) clearTimeout(toastTimer);
            toast.value.visible = false;
        };

        // 确认对话框状态
        const showConfirmDialog = ref(false);
        const confirmTitle = ref('确认操作');
        const confirmMessage = ref('');
        let confirmCallback = null;

        // 引用
        const messagesContainer = ref(null);
        const textareaInput = ref(null);

        // 当前流式输出容器的 DOM 引用
        let currentStreamContentDiv = null;
        let currentThinkingContentDiv = null;
        let currentThinkingSectionDiv = null;
        let currentThinkingContentWrapper = null;

        // 用于中断流式请求的 AbortController
        let abortController = null;

        // ===== 初始化 =====
        onMounted(async () => {
            APP_UTILS.setupMarkdown();
            APP_API.getAnonymousId();
            await restoreAuth();
        });

        onBeforeUnmount(() => {
            if (evaluationPollTimer) clearTimeout(evaluationPollTimer);
            if (toastTimer) clearTimeout(toastTimer);
        });

        // ===== 工具函数（使用 utils.js） =====
        const { generateId, formatFileSize, renderMarkdown, processReferences, processRecommendations } = APP_UTILS;

        // ===== 认证处理 =====
        const authTitle = computed(() => authMode.value === 'login' ? '登录蜂巢智能' : '创建账号');
        const authSubtitle = computed(() => authMode.value === 'login'
            ? '继续你的会话、文件和任务'
            : '注册后自动进入工作台');
        const authSubmitLabel = computed(() => authMode.value === 'login' ? '登录' : '注册并进入');
        const userInitial = computed(() => {
            const username = authUser.value?.username || 'U';
            return username.trim().slice(0, 1).toUpperCase();
        });

        const restoreAuth = async () => {
            const state = APP_API.getAuthState();
            if (!state.isAuthenticated) {
                authReady.value = true;
                isAuthenticated.value = false;
                return;
            }

            try {
                const currentUser = await APP_API.getCurrentUser(backendUrl.value);
                if (!currentUser || currentUser.isAnonymous) {
                    APP_API.logout();
                    authReady.value = true;
                    isAuthenticated.value = false;
                    return;
                }

                authUser.value = {
                    userId: currentUser.userId,
                    username: state.user?.username || '已登录用户'
                };
                isAuthenticated.value = true;
                authReady.value = true;
                await enterApplication();
            } catch (error) {
                APP_API.logout();
                authReady.value = true;
                isAuthenticated.value = false;
                authError.value = '登录状态已失效，请重新登录';
            }
        };

        const enterApplication = async () => {
            await testConnection();
            await loadChatsFromStorage();
            await createNewChat();
        };

        const switchAuthMode = (mode) => {
            authMode.value = mode;
            authError.value = '';
            authForm.value.confirmPassword = '';
        };

        const submitAuth = async () => {
            if (authLoading.value) return;

            const username = authForm.value.username.trim();
            const password = authForm.value.password;
            const confirmPassword = authForm.value.confirmPassword;
            authError.value = '';

            if (!username) {
                authError.value = '请输入用户名';
                return;
            }
            if (!password) {
                authError.value = '请输入密码';
                return;
            }
            if (authMode.value === 'register') {
                if (username.length < 2) {
                    authError.value = '用户名至少 2 个字符';
                    return;
                }
                if (password.length < 4) {
                    authError.value = '密码至少 4 位';
                    return;
                }
                if (password !== confirmPassword) {
                    authError.value = '两次输入的密码不一致';
                    return;
                }
            }

            authLoading.value = true;
            const anonymousId = APP_API.getAnonymousId();
            try {
                const identity = authMode.value === 'login'
                    ? await APP_API.login(backendUrl.value, username, password)
                    : await APP_API.register(backendUrl.value, username, password);

                authUser.value = {
                    userId: identity.userId,
                    username: identity.username
                };
                isAuthenticated.value = true;
                authForm.value = { username: '', password: '', confirmPassword: '' };

                try {
                    await APP_API.syncAnonymousSessions(backendUrl.value, anonymousId);
                } catch (syncError) {
                    console.warn('同步匿名会话失败:', syncError);
                }

                await enterApplication();
                showToast(authMode.value === 'login' ? '登录成功' : '注册成功', 'success');
            } catch (error) {
                authError.value = error.message || '认证失败';
            } finally {
                authLoading.value = false;
            }
        };

        const logout = () => {
            if (abortController) {
                abortController.abort();
                abortController = null;
            }
            APP_API.logout();
            isAuthenticated.value = false;
            authUser.value = null;
            chatList.value = [];
            currentChatId.value = null;
            inputMessage.value = '';
            selectedFile.value = null;
            uploadedFileId.value = null;
            isSending.value = false;
            workspaceMode.value = 'chat';
            evaluationRuns.value = [];
            selectedEvaluation.value = null;
            showEvaluationCreate.value = false;
            if (evaluationPollTimer) {
                clearTimeout(evaluationPollTimer);
                evaluationPollTimer = null;
            }
            authMode.value = 'login';
            showToast('已退出登录', 'info');
        };

        // ===== 直接更新流式输出的 DOM =====
        const updateStreamContent = (content, isThinking = false) => {
            if (isThinking && currentThinkingContentDiv) {
                const html = renderMarkdown(content);
                currentThinkingContentDiv.innerHTML = html;
                if (typeof hljs !== 'undefined') {
                    currentThinkingContentDiv.querySelectorAll('pre code').forEach((block) => {
                        hljs.highlightElement(block);
                    });
                }
            } else if (currentStreamContentDiv) {
                const html = renderMarkdown(content);
                currentStreamContentDiv.innerHTML = html;
                if (typeof hljs !== 'undefined') {
                    currentStreamContentDiv.querySelectorAll('pre code').forEach((block) => {
                        hljs.highlightElement(block);
                    });
                }
            }
            if (messagesContainer.value) {
                messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight;
            }
        };

        // ===== API 相关 =====
        const testConnection = async () => {
            const result = await APP_API.testConnection(backendUrl.value);
            if (result.success) {
                connectionError.value = null;
            } else {
                connectionError.value = result.error;
            }
        };

        const loadChatsFromStorage = async () => {
            chatList.value = await APP_API.loadChats(backendUrl.value);
        };

        const selectChat = async (chatId) => {
            currentChatId.value = chatId;

            const chat = chatList.value.find(c => c.id === chatId);
            if (chat && chat.isNew) {
                return;
            }

            const sessionData = await APP_API.getChatDetail(backendUrl.value, chatId);
            if (sessionData) {
                const chat = chatList.value.find(c => c.id === chatId);
                if (chat) {
                    chat.agentType = sessionData.agentType;
                    chat.fileid = sessionData.fileid;
                    chat.messages = [];

                    if (sessionData.messages && Array.isArray(sessionData.messages)) {
                        sessionData.messages.forEach(msg => {
                            if (msg.question) {
                                chat.messages.push({
                                    id: 'user_' + msg.id,
                                    role: 'user',
                                    content: msg.question,
                                    file: !!msg.fileid,
                                    fileName: msg.fileid ? '已上传文件' : null,
                                    timestamp: msg.createTime ? new Date(msg.createTime).getTime() : Date.now()
                                });
                            }

                            if (msg.answer || msg.thinking) {
                                const reference = processReferences(msg.reference);
                                const showRef = false;
                                const thinkingContent = msg.thinking || '';
                                chat.messages.push({
                                    id: 'assistant_' + msg.id,
                                    role: 'assistant',
                                    content: msg.answer || '',
                                    thinking: thinkingContent ? [thinkingContent] : [],
                                    timeline: thinkingContent ? [{ type: 'thinking', content: thinkingContent }] : [],
                                    reference: reference,
                                    recommend: [],
                                    showTimeline: false,
                                    showReference: showRef,
                                    hasThinking: !!thinkingContent,
                                    timestamp: msg.createTime ? new Date(msg.createTime).getTime() : Date.now()
                                });
                            }
                        });
                    }

                    const firstUserMessage = chat.messages.find(m => m.role === 'user');
                    if (firstUserMessage && firstUserMessage.content) {
                        chat.title = firstUserMessage.content.substring(0, 20) + (firstUserMessage.content.length > 20 ? '...' : '');
                    }
                }
            }

            nextTick(() => {
                // Vue 模板会自动渲染参考来源，不需要手动操作 DOM
                scrollToBottom();
            });
        };

        const deleteChat = async (chatId) => {
            confirmTitle.value = '确认删除';
            confirmMessage.value = '删除该会话后将无法恢复，是否继续？';
            confirmCallback = async () => {
                const result = await APP_API.deleteChat(backendUrl.value, chatId);
                if (result.success) {
                    const index = chatList.value.findIndex(c => c.id === chatId);
                    if (index !== -1) {
                        chatList.value.splice(index, 1);
                        if (currentChatId.value === chatId) {
                            if (chatList.value.length > 0) {
                                selectChat(chatList.value[0].id);
                            } else {
                                createNewChat();
                            }
                        }
                    }
                } else {
                    showToast('删除失败: ' + (result.message || result.error || '未知错误'));
                }
                showConfirmDialog.value = false;
            };
            showConfirmDialog.value = true;
        };

        // ===== 文件处理 =====
        const handleFileSelect = async (event) => {
            const files = event.target.files;
            if (files.length > 0) {
                if (selectedFile.value) {
                    showToast('已上传文件，请先删除当前文件再上传新文件（限1个）');
                    return;
                }
                await handleFile(files[0]);
            }
            event.target.value = '';
        };

        const handleFile = async (file) => {
            selectedFile.value = file;
            isUploading.value = true;
            uploadedFileId.value = null;

            try {
                const validTypes = SUPPORTED_FILE_TYPES.mime;
                const validExts = SUPPORTED_FILE_TYPES.extensions;
                const fileExt = file.name.split('.').pop().toLowerCase();

                if (!validTypes.includes(file.type) && !validExts.includes(fileExt)) {
                    showToast('不支持的文件类型，请上传常见文档、表格、演示文稿、文本或图片格式');
                    removeFile();
                    return;
                }

                const result = await APP_API.uploadFile(backendUrl.value, file);
                uploadedFileId.value = result.fileId;
            } catch (error) {
                console.error('文件上传错误:', error);
                showToast(error.message);
                removeFile();
            } finally {
                isUploading.value = false;
            }
        };

        const removeFile = () => {
            selectedFile.value = null;
            uploadedFileId.value = null;
        };

        // ===== 键盘事件 =====
        const onEnterKey = (event) => {
            // IME 输入法组合中（中文输入法等），Enter 确认输入内容，不发送
            if (event.isComposing || event.keyCode === 229) return;
            sendMessage();
        };

        // ===== 消息发送和流式处理 =====
        const sendMessage = async (presetMessage = null) => {
            if (!isAuthenticated.value) {
                showToast('请先登录后再开始对话');
                return;
            }
            if (isSending.value || isUploading.value) return;

            const message = presetMessage || inputMessage.value.trim();
            if (!message && !selectedFile.value) return;
            const hasFile = !!selectedFile.value;
            currentRecommendMsgId.value = null;
            isSending.value = true;

            if (!presetMessage) {
                inputMessage.value = '';
            }
            const fileToSend = selectedFile.value;
            const fileIdToSend = uploadedFileId.value;
            if (textareaInput.value) {
                textareaInput.value.style.height = 'auto';
            }

            const chat = currentChat.value;
            if (chat.isNew) {
                chat.isNew = false;
            }

            const userMsg = {
                id: generateId(),
                role: 'user',
                content: message,
                file: hasFile,
                fileName: fileToSend ? fileToSend.name : null,
                timestamp: Date.now()
            };
            chat.messages.push(userMsg);

            if (chat.messages.filter(m => m.role === 'user').length === 1 && message) {
                chat.title = message.substring(0, 20) + (message.length > 20 ? '...' : '');
            }

            let aiMsg = {
                id: generateId(),
                role: 'assistant',
                content: '',
                thinking: [],
                timeline: [],
                reference: [],
                recommend: [],
                showTimeline: true,
                showReference: false,
                hasThinking: false,
                timestamp: Date.now()
            };
            chat.messages.push(aiMsg);
            // 重新赋值为 Vue proxy 版本，后续修改才能触发响应式更新
            aiMsg = chat.messages[chat.messages.length - 1];

            await nextTick();

            const messageElements = messagesContainer.value.querySelectorAll('.message.assistant');
            const aiMessageElement = messageElements[messageElements.length - 1];

            if (aiMessageElement) {
                const textContentDiv = aiMessageElement.querySelector('.text-content');
                if (textContentDiv) {
                    currentStreamContentDiv = textContentDiv;
                }
            }

            if (messagesContainer.value) {
                messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight;
            }

            if (selectedAgent.value === 'file' && hasFile && fileIdToSend) {
                try {
                    const result = await APP_API.askFile(
                        backendUrl.value,
                        fileIdToSend,
                        message || '请总结这个文档'
                    );
                    aiMsg.content = result.answer || '不知道';
                    aiMsg.showTimeline = false;
                    updateStreamContent(aiMsg.content);
                } catch (error) {
                    console.error('文件问答错误:', error);
                    showToast(error.message);
                    if (chat && chat.messages.length >= 2) {
                        const lastTwo = chat.messages.slice(-2);
                        if (lastTwo[0].role === 'user' && lastTwo[1].role === 'assistant') {
                            chat.messages.splice(chat.messages.length - 2, 2);
                        }
                    }
                } finally {
                    isSending.value = false;
                    abortController = null;
                    currentStreamContentDiv = null;
                    currentThinkingContentDiv = null;
                    currentThinkingSectionDiv = null;
                    currentThinkingContentWrapper = null;
                }
                return;
            }

            const apiUrl = APP_API.getStreamChatUrl(backendUrl.value);
            const prefixedMessage = APP_API.buildPrefixedMessage(message, selectedAgent.value, hasFile && fileIdToSend);

            try {
                abortController = new AbortController();
                const signal = abortController.signal;

                const body = {
                    message: prefixedMessage,
                    conversationId: currentChatId.value,
                    fileIds: hasFile && fileIdToSend ? [fileIdToSend] : [],
                    online: true,
                };

                const response = await fetch(apiUrl, {
                    method: 'POST',
                    headers: APP_API.authHeaders({
                        'Content-Type': 'application/json',
                        'Accept': 'text/event-stream',
                        'Cache-Control': 'no-cache',
                        'Connection': 'keep-alive'
                    }),
                    body: JSON.stringify(body),
                    signal: signal
                });

                if (!response.ok) {
                    let errorMsg = `请求失败 (${response.status})`;
                    try {
                        const errorBody = await response.json();
                        if (errorBody && errorBody.message) {
                            errorMsg = errorBody.message;
                        }
                    } catch (e) {
                        // 响应体不是 JSON，使用默认错误消息
                    }
                    throw new Error(errorMsg);
                }

                const reader = response.body.getReader();
                const decoder = new TextDecoder('utf-8');
                let buffer = '';
                let thinkingContent = '';

                while (true) {
                    const { done, value } = await reader.read();
                    if (done) break;

                    const chunk = decoder.decode(value, { stream: true });
                    buffer += chunk;

                    let lineEndIndex;
                    while ((lineEndIndex = buffer.indexOf('\n')) !== -1) {
                        const line = buffer.substring(0, lineEndIndex);
                        buffer = buffer.substring(lineEndIndex + 1);

                        if (line.startsWith('data: ')) {
                            let dataStr = line.slice(6);

                            if (dataStr.trim() === STREAM_TYPES.DONE) {
                                isSending.value = false;
                                abortController = null;
                                currentStreamContentDiv = null;
                                currentThinkingContentDiv = null;
                                currentThinkingSectionDiv = null;
                                currentThinkingContentWrapper = null;
                                return;
                            }

                            if (dataStr.trim() === '') continue;

                            try {
                                if (dataStr.includes(STREAM_TYPES.DONE)) {
                                    const parts = dataStr.split(STREAM_TYPES.DONE);
                                    dataStr = parts[0];
                                }

                                const data = JSON.parse(dataStr);
                                processStreamData(data, aiMsg, thinkingContent);
                            } catch (e) {
                                console.warn('解析数据失败:', dataStr, e);
                            }
                        } else if (line.trim() !== '') {
                            let cleanLine = line.replace(/^data:\s*/, '').trim();

                            if (cleanLine === STREAM_TYPES.DONE) {
                                isSending.value = false;
                                abortController = null;
                                currentStreamContentDiv = null;
                                currentThinkingContentDiv = null;
                                currentThinkingSectionDiv = null;
                                currentThinkingContentWrapper = null;
                                return;
                            }

                            if (cleanLine && cleanLine.startsWith('{') && cleanLine.endsWith('}')) {
                                try {
                                    const data = JSON.parse(cleanLine);
                                    processStreamData(data, aiMsg, thinkingContent);
                                } catch (e) {
                                    console.warn('解析JSON行失败:', cleanLine, e);
                                }
                            }
                        }
                    }
                }

                if (buffer.trim() !== '') {
                    let cleanBuffer = buffer.replace(/^data:\s*/, '').trim();

                    if (cleanBuffer === STREAM_TYPES.DONE) {
                        isSending.value = false;
                        currentStreamContentDiv = null;
                        currentThinkingContentDiv = null;
                        currentThinkingSectionDiv = null;
                        currentThinkingContentWrapper = null;
                        return;
                    }

                    if (cleanBuffer && cleanBuffer.startsWith('{') && cleanBuffer.endsWith('}')) {
                        try {
                            const data = JSON.parse(cleanBuffer);
                            if (data.type === STREAM_TYPES.TEXT && data.content) {
                                aiMsg.content += data.content;
                                updateStreamContent(aiMsg.content);
                            } else if (data.type === STREAM_TYPES.COMPLETE) {
                                if (aiMsg.hasThinking) {
                                    aiMsg.showThinking = false;
                                }
                                isSending.value = false;
                            }
                        } catch (e) {
                            console.warn('解析剩余数据失败:', cleanBuffer, e);
                        }
                    }
                }

                isSending.value = false;
                currentStreamContentDiv = null;
                currentThinkingContentDiv = null;
                currentThinkingSectionDiv = null;
                currentThinkingContentWrapper = null;

            } catch (error) {
                console.error('请求错误:', error);
                if (error.name !== 'AbortError') {
                    showToast(error.message);
                    // 移除不合法的 user + assistant 消息对
                    const chat = currentChat.value;
                    if (chat && chat.messages.length >= 2) {
                        const lastTwo = chat.messages.slice(-2);
                        if (lastTwo[0].role === 'user' && lastTwo[1].role === 'assistant') {
                            chat.messages.splice(chat.messages.length - 2, 2);
                        }
                    }
                }
                isSending.value = false;
                abortController = null;
                currentStreamContentDiv = null;
                currentThinkingContentDiv = null;
                currentThinkingSectionDiv = null;
                currentThinkingContentWrapper = null;
            }
        };

        const processStreamData = (data, aiMsg, thinkingContent) => {
            if (data.type === STREAM_TYPES.TEXT && data.content) {
                aiMsg.content += data.content;
                updateStreamContent(aiMsg.content);
            } else if (data.type === STREAM_TYPES.THINKING && data.content) {
                aiMsg.hasThinking = true;
                aiMsg.thinking.push(data.content);
                // 追加到时间线：如果最后一条是 thinking，合并内容；否则新建
                const last = aiMsg.timeline[aiMsg.timeline.length - 1];
                if (last && last.type === 'thinking') {
                    last.content += data.content;
                } else {
                    aiMsg.timeline.push({ type: 'thinking', content: data.content });
                }
                if (messagesContainer.value) {
                    messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight;
                }
            } else if (data.type === STREAM_TYPES.TOOL_START) {
                aiMsg.timeline.push({
                    type: 'tool',
                    toolName: data.toolName || 'unknown',
                    toolCallId: data.toolCallId || '',
                    status: 'running'
                });
                if (messagesContainer.value) {
                    messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight;
                }
            } else if (data.type === STREAM_TYPES.TOOL_END) {
                const toolCallId = data.toolCallId || '';
                const toolName = data.toolName || 'unknown';
                const entry = [...aiMsg.timeline]
                    .reverse()
                    .find(t => t.type === 'tool'
                        && t.status === 'running'
                        && ((toolCallId && t.toolCallId === toolCallId) || (!toolCallId && t.toolName === toolName)));
                if (entry) {
                    entry.status = 'completed';
                } else {
                    aiMsg.timeline.push({
                        type: 'tool',
                        toolName,
                        toolCallId,
                        status: 'completed'
                    });
                }
            } else if (data.type === STREAM_TYPES.REFERENCE && data.content) {
                try {
                    let refsData = data.content;
                    if (typeof refsData === 'string') {
                        refsData = JSON.parse(refsData);
                    }
                    if (refsData.data && refsData.data.content) {
                        refsData = refsData.data.content;
                    }
                    if (Array.isArray(refsData)) {
                        aiMsg.reference = processReferences(refsData);
                        if (aiMsg.reference.length > 0) {
                            aiMsg.showReference = true;
                        }
                    }
                } catch (e) {
                    console.warn('解析reference失败:', e, '原始数据:', data.content);
                }
            } else if (data.type === STREAM_TYPES.RECOMMEND && data.content) {
                try {
                    let recommendData = data.content;
                    if (typeof recommendData === 'string') {
                        recommendData = JSON.parse(recommendData);
                    }
                    if (Array.isArray(recommendData)) {
                        aiMsg.recommend = processRecommendations(recommendData);
                    }
                } catch (e) {
                    console.warn('解析recommend失败:', e, '原始数据:', data.content);
                }
            } else if (data.type === STREAM_TYPES.ERROR) {
                aiMsg.timeline.push({
                    type: 'error',
                    message: data.message || data.content || '未知错误',
                    detail: data.detail || '',
                    code: data.code || ''
                });
                if (messagesContainer.value) {
                    messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight;
                }
            } else if (data.type === STREAM_TYPES.COMPLETE) {
                const hasError = aiMsg.timeline.some(t => t.type === 'error');
                aiMsg.showTimeline = hasError;
                isSending.value = false;
                currentRecommendMsgId.value = aiMsg.id;
                currentStreamContentDiv = null;
                currentThinkingContentDiv = null;
                currentThinkingSectionDiv = null;
                currentThinkingContentWrapper = null;
            }
        };

        const stopMessage = async () => {
            if (!isSending.value) return;

            if (abortController) {
                abortController.abort();
                abortController = null;
            }

            await APP_API.stopStream(backendUrl.value, currentChatId.value);

            isSending.value = false;
            currentStreamContentDiv = null;
            currentThinkingContentDiv = null;
            currentThinkingSectionDiv = null;
            currentThinkingContentWrapper = null;
        };

        // ===== RAG 测评 =====
        const completedEvaluationCount = computed(() => (
            evaluationRuns.value.filter(run => run.status === 'completed').length
        ));
        const runningEvaluationCount = computed(() => (
            evaluationRuns.value.filter(run => ['queued', 'running'].includes(run.status)).length
        ));
        const evaluationMetricRows = computed(() => {
            const summary = selectedEvaluation.value?.report?.summary || {};
            const definitions = selectedEvaluation.value?.metricDefinitions || {};
            return Object.entries(summary).map(([name, metricSummary]) => ({
                name,
                summary: metricSummary,
                definition: definitions[name] || {
                    label: name,
                    stage: 'custom',
                    description: '自定义测评指标。',
                    scoreMeaning: '请结合该指标的定义与输入数据解读分数。'
                }
            }));
        });

        const hasActiveEvaluation = () => (
            evaluationRuns.value.some(run => ['queued', 'running'].includes(run.status))
            || ['queued', 'running'].includes(selectedEvaluation.value?.status)
        );

        const scheduleEvaluationPoll = () => {
            if (evaluationPollTimer) clearTimeout(evaluationPollTimer);
            evaluationPollTimer = null;
            if (workspaceMode.value !== 'evaluations' || !hasActiveEvaluation()) return;
            evaluationPollTimer = setTimeout(async () => {
                await loadEvaluationRuns(false);
                if (selectedEvaluation.value) {
                    await loadEvaluationDetail(selectedEvaluation.value.id, false);
                }
                scheduleEvaluationPoll();
            }, 3000);
        };

        const loadEvaluationMetadata = async () => {
            if (evaluationMetadata.value) return;
            evaluationMetadata.value = await APP_API.getRagEvaluationMetadata(backendUrl.value);
        };

        const loadEvaluationRuns = async (showLoading = true) => {
            if (showLoading) evaluationLoading.value = true;
            try {
                evaluationRuns.value = await APP_API.loadRagEvaluations(backendUrl.value);
            } catch (error) {
                showToast(error.message || '获取测评列表失败');
            } finally {
                if (showLoading) evaluationLoading.value = false;
            }
        };

        const loadEvaluationDetail = async (evaluationId, showLoading = true) => {
            if (showLoading) evaluationLoading.value = true;
            try {
                selectedEvaluation.value = await APP_API.getRagEvaluationDetail(
                    backendUrl.value,
                    evaluationId
                );
            } catch (error) {
                showToast(error.message || '获取测评详情失败');
            } finally {
                if (showLoading) evaluationLoading.value = false;
            }
        };

        const switchWorkspace = async (mode) => {
            workspaceMode.value = mode;
            if (mode !== 'evaluations') {
                if (evaluationPollTimer) clearTimeout(evaluationPollTimer);
                evaluationPollTimer = null;
                return;
            }
            await Promise.all([loadEvaluationRuns(), loadEvaluationMetadata()]);
            scheduleEvaluationPoll();
        };

        const refreshEvaluations = async () => {
            await loadEvaluationRuns();
            if (selectedEvaluation.value) {
                await loadEvaluationDetail(selectedEvaluation.value.id);
            }
            scheduleEvaluationPoll();
        };

        const openEvaluationDetail = async (evaluationId) => {
            await loadEvaluationDetail(evaluationId);
            scheduleEvaluationPoll();
        };

        const closeEvaluationDetail = () => {
            selectedEvaluation.value = null;
            scheduleEvaluationPoll();
        };

        const resetEvaluationCreate = () => {
            evaluationCreateForm.value = { name: '', threshold: 0.7 };
            evaluationCreateError.value = '';
            evaluationDatasetFile.value = null;
            evaluationDatasetPreview.value = null;
            evaluationDatasetPayload.value = null;
        };

        const openEvaluationCreate = async () => {
            resetEvaluationCreate();
            showEvaluationCreate.value = true;
            try {
                await loadEvaluationMetadata();
            } catch (error) {
                evaluationCreateError.value = error.message || '读取模型配置失败';
            }
        };

        const closeEvaluationCreate = () => {
            if (evaluationCreating.value) return;
            showEvaluationCreate.value = false;
            resetEvaluationCreate();
        };

        const handleEvaluationDataset = async (event) => {
            const file = event.target.files?.[0];
            event.target.value = '';
            evaluationCreateError.value = '';
            evaluationDatasetFile.value = null;
            evaluationDatasetPreview.value = null;
            evaluationDatasetPayload.value = null;
            if (!file) return;
            if (file.size > 10 * 1024 * 1024) {
                evaluationCreateError.value = '数据集不能超过 10 MB';
                return;
            }
            try {
                const payload = JSON.parse(await file.text());
                const samples = Array.isArray(payload)
                    ? payload
                    : payload?.samples || payload?.goldens;
                if (!Array.isArray(samples) || samples.length === 0) {
                    throw new Error('数据集必须是非空数组，或包含非空 samples/goldens 数组');
                }
                if (samples.length > 1000) {
                    throw new Error('单次测评最多支持 1000 条样本');
                }
                let referenceCount = 0;
                let contextCount = 0;
                samples.forEach((sample, index) => {
                    if (!sample || typeof sample !== 'object' || Array.isArray(sample)) {
                        throw new Error(`第 ${index + 1} 条样本必须是对象`);
                    }
                    const question = sample.user_input || sample.question || sample.input;
                    if (!String(question || '').trim()) {
                        throw new Error(`第 ${index + 1} 条样本缺少 user_input/question/input`);
                    }
                    if (sample.reference || sample.expected_output) referenceCount += 1;
                    const contexts = sample.retrieved_contexts || sample.retrieval_context || [];
                    if (Array.isArray(contexts)) contextCount += contexts.length;
                });
                evaluationDatasetFile.value = file;
                evaluationDatasetPayload.value = payload;
                evaluationDatasetPreview.value = {
                    sampleCount: samples.length,
                    referenceCount,
                    contextCount
                };
                if (!evaluationCreateForm.value.name) {
                    evaluationCreateForm.value.name = file.name.replace(/\.json$/i, '') + ' 测评';
                }
            } catch (error) {
                evaluationCreateError.value = error.message || 'JSON 数据集解析失败';
            }
        };

        const submitEvaluation = async () => {
            if (evaluationCreating.value) return;
            evaluationCreateError.value = '';
            if (!evaluationCreateForm.value.name.trim()) {
                evaluationCreateError.value = '请输入测评名称';
                return;
            }
            if (!evaluationDatasetPayload.value || !evaluationDatasetFile.value) {
                evaluationCreateError.value = '请选择有效的 JSON 数据集';
                return;
            }
            evaluationCreating.value = true;
            try {
                const created = await APP_API.createRagEvaluation(backendUrl.value, {
                    name: evaluationCreateForm.value.name.trim(),
                    datasetName: evaluationDatasetFile.value.name,
                    dataset: evaluationDatasetPayload.value,
                    threshold: Number(evaluationCreateForm.value.threshold)
                });
                showEvaluationCreate.value = false;
                resetEvaluationCreate();
                await loadEvaluationRuns(false);
                await loadEvaluationDetail(created.id, false);
                showToast('测评已创建，正在后台运行', 'success');
                scheduleEvaluationPoll();
            } catch (error) {
                evaluationCreateError.value = error.message || '创建测评失败';
            } finally {
                evaluationCreating.value = false;
            }
        };

        const formatEvaluationDate = (value) => {
            if (!value) return '--';
            const date = new Date(value);
            if (Number.isNaN(date.getTime())) return value;
            return new Intl.DateTimeFormat('zh-CN', {
                month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'
            }).format(date);
        };
        const formatScore = (score) => (
            score === null || score === undefined ? '--' : `${(Number(score) * 100).toFixed(1)}%`
        );
        const formatPercent = (score) => (
            score === null || score === undefined ? '--' : `${Math.round(Number(score) * 100)}%`
        );
        const scoreWidth = (score) => (
            score === null || score === undefined ? '0%' : `${Math.max(0, Math.min(100, Number(score) * 100))}%`
        );
        const stageHeight = (score) => (
            score === null || score === undefined ? '8px' : `${10 + Math.max(0, Math.min(1, Number(score))) * 28}px`
        );
        const statusLabel = (status) => ({
            queued: '等待中', running: '运行中', completed: '已完成', failed: '失败'
        }[status] || status);
        const statusIcon = (status) => ({
            queued: 'fas fa-clock',
            running: 'fas fa-spinner fa-spin',
            completed: 'fas fa-circle-check',
            failed: 'fas fa-circle-xmark'
        }[status] || 'fas fa-circle-info');

        // ===== UI 交互 =====
        const selectAgent = (agentId) => {
            if (selectedFile.value) {
                selectedFile.value = null;
                uploadedFileId.value = null;
            }
            selectedAgent.value = agentId;
        };

        const quickPrompt = (prompt) => {
            inputMessage.value = prompt;
            nextTick(() => {
                textareaInput.value?.focus();
            });
        };

        const clearAllRecommendQuestions = () => {
            if (currentChat.value && currentChat.value.messages) {
                currentChat.value.messages.forEach(msg => {
                    msg.recommend = [];
                });
            }
        };

        const sendRecommendQuestion = (question) => {
            if (isSending.value || isUploading.value) return;
            sendMessage(question);
        };

        const createNewChat = async () => {
            if (!isAuthenticated.value) return;
            const existingNewChat = chatList.value.find(c => c.isNew);
            if (existingNewChat) {
                currentChatId.value = existingNewChat.id;
                return;
            }

            try {
                const result = await APP_API.createSession(backendUrl.value);
                const cid = result.conversationId;
                const newChat = { id: cid, title: '新对话', messages: [], isNew: true };
                chatList.value.unshift(newChat);
                currentChatId.value = newChat.id;
            } catch (e) {
                const newChat = { id: generateId(), title: '新对话', messages: [], isNew: true };
                chatList.value.unshift(newChat);
                currentChatId.value = newChat.id;
            }
        };

        const toggleThinking = (msgId) => {
            // 兼容旧调用，实际操作 timeline 的展开/折叠
            const chat = currentChat.value;
            if (!chat) return;
            const msg = chat.messages.find(m => m.id === msgId);
            if (msg) {
                msg.showTimeline = !msg.showTimeline;
            }
        };

        const toggleTimeline = (msgId) => {
            const chat = currentChat.value;
            if (!chat) return;
            const msg = chat.messages.find(m => m.id === msgId);
            if (msg) {
                msg.showTimeline = !msg.showTimeline;
            }
        };

        const toggleReference = (msgId) => {
            const chat = currentChat.value;
            if (!chat) return;
            const msg = chat.messages.find(m => m.id === msgId);
            if (msg) {
                msg.showReference = !msg.showReference;
            }
        };

        const currentChat = computed(() => {
            return chatList.value.find(c => c.id === currentChatId.value);
        });

        const isLastMessage = (msg) => {
            const chat = currentChat.value;
            if (!chat || chat.messages.length === 0) return false;
            const lastMsg = chat.messages[chat.messages.length - 1];
            return lastMsg.id === msg.id;
        };

        const copyMessage = async (msg) => {
            const textToCopy = msg.content || '';
            if (!textToCopy) return;

            try {
                if (navigator.clipboard && window.isSecureContext) {
                    await navigator.clipboard.writeText(textToCopy);
                } else {
                    const textarea = document.createElement('textarea');
                    textarea.value = textToCopy;
                    textarea.style.position = 'fixed';
                    textarea.style.opacity = '0';
                    document.body.appendChild(textarea);
                    textarea.select();
                    document.execCommand('copy');
                    document.body.removeChild(textarea);
                }
                msg.copied = true;
                setTimeout(() => { msg.copied = false; }, 2000);
            } catch (error) {
                console.error('复制失败:', error);
            }
        };

        const canSend = computed(() => {
            if (isSending.value) return false;
            if (isUploading.value) return false;
            return inputMessage.value.trim().length > 0 || selectedFile.value;
        });

        const scrollToBottom = () => {
            return nextTick(() => {
                if (messagesContainer.value) {
                    messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight;
                }
            });
        };

        const confirmOk = () => {
            if (confirmCallback) {
                confirmCallback();
            }
        };

        const confirmCancel = () => {
            showConfirmDialog.value = false;
            confirmCallback = null;
        };

        watch(inputMessage, () => {
            nextTick(() => {
                if (textareaInput.value) {
                    textareaInput.value.style.height = 'auto';
                    textareaInput.value.style.height = textareaInput.value.scrollHeight + 'px';
                }
            });
        });

        return {
            authReady,
            isAuthenticated,
            authUser,
            authMode,
            authForm,
            authError,
            authLoading,
            showPassword,
            authTitle,
            authSubtitle,
            authSubmitLabel,
            userInitial,
            switchAuthMode,
            submitAuth,
            logout,
            workspaceMode,
            switchWorkspace,
            evaluationRuns,
            evaluationLoading,
            evaluationMetadata,
            selectedEvaluation,
            completedEvaluationCount,
            runningEvaluationCount,
            evaluationMetricRows,
            showEvaluationCreate,
            evaluationCreating,
            evaluationCreateError,
            evaluationDatasetFile,
            evaluationDatasetPreview,
            evaluationCreateForm,
            refreshEvaluations,
            openEvaluationDetail,
            closeEvaluationDetail,
            openEvaluationCreate,
            closeEvaluationCreate,
            handleEvaluationDataset,
            submitEvaluation,
            formatEvaluationDate,
            formatScore,
            formatPercent,
            scoreWidth,
            stageHeight,
            statusLabel,
            statusIcon,
            toast,
            showToast,
            hideToast,
            backendUrl,
            connectionError,
            agents,
            selectedAgent,
            chatList,
            currentChatId,
            currentChat,
            inputMessage,
            selectedFile,
            isUploading,
            isDragOver,
            isSending,
            currentRecommendMsgId,
            canSend,
            messagesContainer,
            textareaInput,
            selectAgent,
            quickPrompt,
            sendRecommendQuestion,
            isLastMessage,
            createNewChat,
            selectChat,
            deleteChat,
            removeFile,
            handleFileSelect,
            onEnterKey,
            sendMessage,
            stopMessage,
            toggleThinking,
            toggleTimeline,
            toggleReference,
            copyMessage,
            renderMarkdown,
            formatFileSize,
            testConnection,
            showConfirmDialog,
            confirmTitle,
            confirmMessage,
            confirmOk,
            confirmCancel
        };
    }
}).mount('#app');
