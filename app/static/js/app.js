const { createApp, ref, computed, nextTick, onMounted, onBeforeUnmount, watch } = Vue;

createApp({
    setup() {
        // ===== 配置和常量 =====
        const backendUrl = ref(APP_CONFIG.backendUrl);
        const connectionError = ref(null);
        const agents = ref(APP_CONSTANTS.AGENTS);
        const { STREAM_TYPES, SUPPORTED_FILE_TYPES } = APP_CONSTANTS;

        // ===== 认证状态 =====
        const fixedUser = { userId: '10000', username: '李富贵' };
        const authReady = ref(true);
        const isAuthenticated = ref(true);
        const authUser = ref({ ...fixedUser });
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
        const evaluationView = ref('runs');
        const evaluationFormMode = ref('create');
        const resumingEvaluationId = ref('');
        const goldenDatasets = ref([]);
        const goldenDatasetsLoading = ref(false);
        const goldenDatasetUploading = ref(false);
        const selectedDatasetPreview = ref(null);
        const defaultEvaluationMetrics = [
            'faithfulness',
            'answer_relevancy',
            'context_precision',
            'context_recall',
            'answer_correctness'
        ];
        const evaluationPublicMetricLabels = {
            context_precision: '上下文精确率',
            answer_correctness: '答案正确性'
        };
        const fixedEvaluationEndpoint = computed(() => {
            const baseUrl = (backendUrl.value || '').replace(/\/$/, '');
            return `${baseUrl}/api/v1/rag/chat`;
        });
        const evaluationCreateForm = ref({
            name: '',
            datasetId: '',
            ragEndpoint: fixedEvaluationEndpoint.value,
            metrics: [],
            concurrency: 3,
            threshold: 0.7,
            modelUrl: '',
            modelKey: '',
            model: ''
        });
        let evaluationPollTimer = null;

        // ===== RAG 知识库状态 =====
        const ragTab = ref('documents');
        const ragDocuments = ref([]);
        const ragDocumentsTotal = ref(0);
        const ragDocumentsLoading = ref(false);
        const ragSelectedDocIds = ref([]);
        const ragFilters = ref({ keyword: '', status: '', enabled: '', sortBy: 'createdAt', sortOrder: 'desc' });
        const ragUploadFile = ref(null);
        const ragUploadTitle = ref('');
        const ragUploadTags = ref('');
        const ragUploading = ref(false);
        const ragTasks = ref([]);
        const ragChatMessages = ref([]);
        const ragChatInput = ref('');
        const ragChatLoading = ref(false);
        let ragDocumentPollTimer = null;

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
            await enterApplication();
        });

        onBeforeUnmount(() => {
            if (evaluationPollTimer) clearTimeout(evaluationPollTimer);
            if (ragDocumentPollTimer) clearTimeout(ragDocumentPollTimer);
            if (toastTimer) clearTimeout(toastTimer);
        });

        // ===== 工具函数（使用 utils.js） =====
        const { generateId, formatFileSize, renderMarkdown, processReferences, processRecommendations } = APP_UTILS;
        const safeArray = (value) => Array.isArray(value) ? value : [];

        // ===== 认证处理 =====
        const userInitial = computed(() => {
            const username = authUser.value?.username || fixedUser.username;
            return username.trim().slice(0, 1).toUpperCase();
        });
        const userDisplayName = computed(() => authUser.value?.username || fixedUser.username);
        const userDisplayId = computed(() => authUser.value?.userId || fixedUser.userId);
        const authTitle = computed(() => '固定用户');
        const authSubtitle = computed(() => '当前用户：李富贵');
        const authSubmitLabel = computed(() => '进入工作台');

        const switchAuthMode = (mode) => {
            authMode.value = mode;
            authError.value = '';
        };

        const submitAuth = async () => {
            authReady.value = true;
            isAuthenticated.value = true;
            authUser.value = { ...fixedUser };
            await enterApplication();
        };

        const logout = () => {
            authReady.value = true;
            isAuthenticated.value = true;
            authUser.value = { ...fixedUser };
        };

        const enterApplication = async () => {
            await testConnection();
            await loadChatsFromStorage();
            await createNewChat();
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

        const isPlainEnter = (event) => (
            event.key === 'Enter'
            && !event.shiftKey
            && !event.ctrlKey
            && !event.altKey
            && !event.metaKey
        );

        const isShiftEnter = (event) => (
            event.key === 'Enter'
            && event.shiftKey
            && !event.ctrlKey
            && !event.altKey
            && !event.metaKey
        );

        const handleMessageKeydown = (event) => {
            if (event.isComposing || event.keyCode === 229) return;
            if (isShiftEnter(event)) {
                event.preventDefault();
                inputMessage.value += '\n';
                return;
            }
            if (isPlainEnter(event)) {
                event.preventDefault();
                sendMessage();
            }
        };

        const handleRagQuestionKeydown = (event) => {
            if (event.isComposing || event.keyCode === 229) return;
            if (isPlainEnter(event)) {
                event.preventDefault();
                sendRagQuestion();
            }
        };

        const handleRagFilterKeyup = (event) => {
            if (event.isComposing || event.keyCode === 229) return;
            if (isPlainEnter(event)) {
                loadRagDocuments();
            }
        };

        // ===== 消息发送和流式处理 =====
        const sendMessage = async (presetMessage = null) => {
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
                        message || '请总结这个文档',
                        {
                            callbacks: {
                                onText: (_delta, fullText) => {
                                    aiMsg.content = fullText;
                                    updateStreamContent(aiMsg.content);
                                },
                                onComplete: (payload) => {
                                    aiMsg.content = payload.answer || aiMsg.content || '不知道';
                                    aiMsg.reference = safeArray(payload.sources);
                                    updateStreamContent(aiMsg.content);
                                },
                                onError: (errorMessage) => {
                                    if (errorMessage) console.warn('文件问答流式响应错误:', errorMessage);
                                }
                            }
                        }
                    );
                    aiMsg.content = result.answer || aiMsg.content || '不知道';
                    aiMsg.reference = safeArray(result.sources);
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
        const safeGoldenDatasets = computed(() => safeArray(goldenDatasets.value));
        const safeEvaluationRuns = computed(() => safeArray(evaluationRuns.value));
        const completedEvaluationCount = computed(() => (
            safeEvaluationRuns.value.filter(run => run.status === 'completed').length
        ));
        const runningEvaluationCount = computed(() => (
            safeEvaluationRuns.value.filter(run => ['queued', 'pending', 'running'].includes(run.status)).length
        ));
        const evaluationMetricOptions = computed(() => {
            const definitions = evaluationMetadata.value?.metrics || {};
            return defaultEvaluationMetrics.map(name => ({
                name,
                label: definitions[name]?.label || evaluationPublicMetricLabels[name] || name.replace(/_/g, ' '),
                description: definitions[name]?.description || ''
            }));
        });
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
        const evaluationCaseRows = computed(() => {
            const sampleCases = selectedEvaluation.value?.sampleCases?.items;
            if (Array.isArray(sampleCases) && sampleCases.length) return sampleCases;
            return safeArray(selectedEvaluation.value?.report?.cases).map((item, index) => ({
                ...item,
                index: index + 1,
                status: 'completed',
                progress: 100
            }));
        });
        const effectiveEvaluationModel = computed(() => {
            const models = evaluationMetadata.value?.models || {};
            const configuredMain = models.main || {};
            const configuredJudge = models.judge || configuredMain;
            const configuredEmbedding = models.embedding || {};
            return {
                main: evaluationCreateForm.value.model.trim() || configuredMain.model || '',
                baseUrl: evaluationCreateForm.value.modelUrl.trim()
                    || configuredJudge.apiBase
                    || configuredMain.apiBase
                    || '',
                embedding: configuredEmbedding.model || '',
                judge: evaluationCreateForm.value.model.trim() || configuredJudge.model || '',
                keyOverridden: Boolean(evaluationCreateForm.value.modelKey.trim())
            };
        });

        const scheduleEvaluationPoll = () => {
            if (evaluationPollTimer) clearTimeout(evaluationPollTimer);
            evaluationPollTimer = null;
        };

        const loadEvaluationMetadata = async () => {
            if (evaluationMetadata.value) return;
            evaluationMetadata.value = await APP_API.getRagEvaluationMetadata(backendUrl.value);
        };

        const loadEvaluationRuns = async (showLoading = true) => {
            if (showLoading) evaluationLoading.value = true;
            try {
                evaluationRuns.value = safeArray(await APP_API.loadEvaluationTasks(backendUrl.value));
            } catch (error) {
                showToast(error.message || '获取测评列表失败');
            } finally {
                if (showLoading) evaluationLoading.value = false;
            }
        };

        const loadEvaluationDetail = async (evaluationId, showLoading = true) => {
            if (showLoading) evaluationLoading.value = true;
            try {
                selectedEvaluation.value = await APP_API.getEvaluationTaskDetail(
                    backendUrl.value,
                    evaluationId,
                    { page: 1, page_size: 20 }
                );
            } catch (error) {
                showToast(error.message || '获取测评详情失败');
            } finally {
                if (showLoading) evaluationLoading.value = false;
            }
        };

        const loadGoldenDatasets = async (showLoading = true) => {
            if (showLoading) goldenDatasetsLoading.value = true;
            try {
                goldenDatasets.value = safeArray(await APP_API.loadGoldenDatasets(backendUrl.value));
                if (!evaluationCreateForm.value.datasetId && safeGoldenDatasets.value.length > 0) {
                    evaluationCreateForm.value.datasetId = safeGoldenDatasets.value[0].id;
                }
            } catch (error) {
                showToast(error.message || '获取黄金数据集失败');
            } finally {
                if (showLoading) goldenDatasetsLoading.value = false;
            }
        };

        const switchWorkspace = async (mode) => {
            workspaceMode.value = mode;
            if (mode !== 'evaluations') {
                if (evaluationPollTimer) clearTimeout(evaluationPollTimer);
                evaluationPollTimer = null;
                if (ragDocumentPollTimer) clearTimeout(ragDocumentPollTimer);
                ragDocumentPollTimer = null;
                return;
            }
            ragTab.value = 'documents';
            await Promise.all([loadRagDocuments(), loadRagTasks()]);
            scheduleRagDocumentPoll();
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
            evaluationFormMode.value = 'create';
            resumingEvaluationId.value = '';
            evaluationCreateForm.value = {
                name: '',
                datasetId: safeGoldenDatasets.value[0]?.id || '',
                ragEndpoint: fixedEvaluationEndpoint.value,
                metrics: [],
                concurrency: 3,
                threshold: 0.7,
                modelUrl: '',
                modelKey: '',
                model: ''
            };
            evaluationCreateError.value = '';
        };

        const openEvaluationCreate = async () => {
            resetEvaluationCreate();
            evaluationFormMode.value = 'create';
            showEvaluationCreate.value = true;
            try {
                await Promise.all([loadEvaluationMetadata(), loadGoldenDatasets(false)]);
                if (!evaluationCreateForm.value.datasetId && safeGoldenDatasets.value.length > 0) {
                    evaluationCreateForm.value.datasetId = safeGoldenDatasets.value[0].id;
                }
            } catch (error) {
                evaluationCreateError.value = error.message || '读取模型配置失败';
            }
        };

        const openEvaluationResume = async (run) => {
            const evaluationId = typeof run === 'string' ? run : run?.id;
            if (!evaluationId) return;
            evaluationCreateError.value = '';
            evaluationFormMode.value = 'resume';
            resumingEvaluationId.value = evaluationId;
            evaluationCreateForm.value = {
                name: typeof run === 'object' ? run?.name || '' : '',
                datasetId: '',
                ragEndpoint: fixedEvaluationEndpoint.value,
                metrics: [...defaultEvaluationMetrics],
                concurrency: 3,
                threshold: 0.7,
                modelUrl: '',
                modelKey: '',
                model: ''
            };
            showEvaluationCreate.value = true;
            try {
                await loadEvaluationMetadata();
                const detail = await APP_API.getEvaluationTaskDetail(
                    backendUrl.value,
                    evaluationId,
                    { page: 1, page_size: 20 }
                );
                selectedEvaluation.value = detail;
                evaluationCreateForm.value = {
                    name: detail.name || '',
                    datasetId: detail.dataset?.id || '',
                    ragEndpoint: detail.ragEndpoint || fixedEvaluationEndpoint.value,
                    metrics: [...(detail.selectedMetrics || defaultEvaluationMetrics)],
                    concurrency: Number(detail.concurrency) || 3,
                    threshold: Number(detail.threshold ?? 0.7),
                    modelUrl: '',
                    modelKey: '',
                    model: ''
                };
            } catch (error) {
                evaluationCreateError.value = error.message || '读取测评任务失败';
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
            if (!file) return;
            if (file.size > 10 * 1024 * 1024) {
                evaluationCreateError.value = '数据集不能超过 10 MB';
                return;
            }
            goldenDatasetUploading.value = true;
            try {
                const uploaded = await APP_API.uploadGoldenDataset(
                    backendUrl.value,
                    file,
                    file.name.replace(/\.[^.]+$/, '')
                );
                await loadGoldenDatasets(false);
                evaluationView.value = 'datasets';
                evaluationCreateForm.value.datasetId = uploaded.id;
                if (!evaluationCreateForm.value.name) {
                    evaluationCreateForm.value.name = `${uploaded.name || file.name.replace(/\.[^.]+$/, '')} 测评`;
                }
                showToast('黄金数据集已上传并通过校验', 'success');
                await previewGoldenDataset(uploaded.id);
            } catch (error) {
                evaluationCreateError.value = error.message || '上传黄金数据集失败';
                showToast(evaluationCreateError.value);
            } finally {
                goldenDatasetUploading.value = false;
            }
        };

        const submitEvaluation = async () => {
            if (evaluationCreating.value) return;
            evaluationCreateError.value = '';
            if (evaluationFormMode.value === 'resume') {
                if (!resumingEvaluationId.value) {
                    evaluationCreateError.value = '测评任务不存在';
                    return;
                }
                evaluationCreating.value = true;
                try {
                    await APP_API.resumeEvaluationTask(
                        backendUrl.value,
                        resumingEvaluationId.value,
                        {
                            model_url: evaluationCreateForm.value.modelUrl.trim() || undefined,
                            model_key: evaluationCreateForm.value.modelKey.trim() || undefined,
                            model: evaluationCreateForm.value.model.trim() || undefined
                        }
                    );
                    const resumedId = resumingEvaluationId.value;
                    showEvaluationCreate.value = false;
                    resetEvaluationCreate();
                    evaluationView.value = 'runs';
                    await loadEvaluationRuns(false);
                    await loadEvaluationDetail(resumedId, false);
                    showToast('测评已继续执行', 'success');
                    scheduleEvaluationPoll();
                } catch (error) {
                    evaluationCreateError.value = error.message || '继续执行测评失败';
                } finally {
                    evaluationCreating.value = false;
                }
                return;
            }
            if (!evaluationCreateForm.value.name.trim()) {
                evaluationCreateError.value = '请输入测评名称';
                return;
            }
            if (!evaluationCreateForm.value.datasetId) {
                evaluationCreateError.value = '请选择黄金数据集';
                return;
            }
            if (!evaluationCreateForm.value.metrics.length) {
                evaluationCreateError.value = '至少选择一个 RAGAS 指标';
                return;
            }
            evaluationCreating.value = true;
            try {
                await APP_API.createEvaluationTask(backendUrl.value, {
                    name: evaluationCreateForm.value.name.trim(),
                    dataset_id: evaluationCreateForm.value.datasetId,
                    rag_endpoint: fixedEvaluationEndpoint.value,
                    metrics: evaluationCreateForm.value.metrics,
                    concurrency: Number(evaluationCreateForm.value.concurrency) || 3,
                    threshold: Number(evaluationCreateForm.value.threshold),
                    model_url: evaluationCreateForm.value.modelUrl.trim() || undefined,
                    model_key: evaluationCreateForm.value.modelKey.trim() || undefined,
                    model: evaluationCreateForm.value.model.trim() || undefined
                });
                showEvaluationCreate.value = false;
                selectedEvaluation.value = null;
                resetEvaluationCreate();
                evaluationView.value = 'runs';
                await loadEvaluationRuns(false);
                showToast('测评已创建，正在后台运行', 'success');
                scheduleEvaluationPoll();
            } catch (error) {
                evaluationCreateError.value = error.message || '创建测评失败';
            } finally {
                evaluationCreating.value = false;
            }
        };

        const previewGoldenDataset = async (datasetId) => {
            if (!datasetId) return;
            try {
                selectedDatasetPreview.value = await APP_API.previewGoldenDataset(
                    backendUrl.value,
                    datasetId,
                    { limit: 5, offset: 0 }
                );
            } catch (error) {
                showToast(error.message || '预览黄金数据集失败');
            }
        };

        const confirmDeleteGoldenDataset = (datasetId) => {
            if (!datasetId) return;
            confirmTitle.value = '删除黄金数据集';
            confirmMessage.value = '确定删除这个黄金数据集吗？已创建的测评记录不会被删除。';
            confirmCallback = async () => {
                showConfirmDialog.value = false;
                confirmCallback = null;
                try {
                    await APP_API.deleteGoldenDataset(backendUrl.value, datasetId);
                    if (evaluationCreateForm.value.datasetId === datasetId) {
                        evaluationCreateForm.value.datasetId = '';
                    }
                    if (selectedDatasetPreview.value?.dataset_id === datasetId) {
                        selectedDatasetPreview.value = null;
                    }
                    await loadGoldenDatasets(false);
                    showToast('黄金数据集已删除', 'success');
                } catch (error) {
                    showToast(error.message || '删除黄金数据集失败');
                }
            };
            showConfirmDialog.value = true;
        };

        const confirmDeleteEvaluation = (evaluationId) => {
            if (!evaluationId) return;
            confirmTitle.value = '删除测评任务';
            confirmMessage.value = '确定删除这个测评任务吗？对应的明细和报告会一并删除。';
            confirmCallback = async () => {
                showConfirmDialog.value = false;
                confirmCallback = null;
                try {
                    await APP_API.deleteEvaluationTask(backendUrl.value, evaluationId);
                    if (selectedEvaluation.value?.id === evaluationId) {
                        selectedEvaluation.value = null;
                    }
                    await loadEvaluationRuns(false);
                    showToast('测评任务已删除', 'success');
                } catch (error) {
                    showToast(error.message || '删除测评任务失败');
                }
            };
            showConfirmDialog.value = true;
        };

        const exportEvaluationReport = (evaluationId, format = 'pdf') => {
            if (!evaluationId) return;
            window.open(APP_API.getEvaluationReportUrl(backendUrl.value, evaluationId, format), '_blank');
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
        const evaluationProgressValue = (run) => {
            const value = Number(run?.progress || 0);
            return Math.max(0, Math.min(100, Number.isFinite(value) ? value : 0));
        };
        const formatEvaluationProgress = (progress) => {
            const value = Math.max(0, Math.min(100, Number(progress || 0)));
            if (!Number.isFinite(value)) return '0%';
            return value % 1 === 0 ? `${value.toFixed(0)}%` : `${value.toFixed(1)}%`;
        };
        const evaluationProgressStyle = (run) => {
            const value = evaluationProgressValue(run);
            return {
                width: `${value}%`,
                minWidth: value > 0 ? '2px' : '0'
            };
        };
        const evaluationSampleProgressText = (run) => {
            const total = Number(run?.totalSamples ?? run?.dataset?.sampleCount ?? 0);
            const completed = Number(run?.completedSamples ?? 0);
            return `${Math.max(0, completed)}/${Math.max(0, total)} 条`;
        };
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
            pending: '待执行', queued: '待执行', running: '执行中', completed: '已完成', failed: '失败'
        }[status] || status);
        const statusIcon = (status) => ({
            pending: 'fas fa-clock',
            queued: 'fas fa-clock',
            running: 'fas fa-spinner fa-spin',
            completed: 'fas fa-circle-check',
            failed: 'fas fa-circle-xmark'
        }[status] || 'fas fa-circle-info');

        // ===== RAG 知识库 =====
        const safeRagDocuments = computed(() => safeArray(ragDocuments.value));
        const safeRagSelectedDocIds = computed(() => safeArray(ragSelectedDocIds.value));
        const safeRagTasks = computed(() => safeArray(ragTasks.value));
        const safeRagChatMessages = computed(() => safeArray(ragChatMessages.value));
        const readyRagDocumentCount = computed(() => (
            safeRagDocuments.value.filter(doc => doc.processingStatus === 'ready').length
        ));
        const enabledRagDocumentCount = computed(() => (
            safeRagDocuments.value.filter(doc => doc.enabled).length
        ));
        const activeRagTaskCount = computed(() => (
            safeRagDocuments.value.filter(doc => !['ready', 'failed'].includes(doc.processingStatus)).length
        ));
        const selectedReadyDocIds = computed(() => (
            safeRagDocuments.value
                .filter(doc => safeRagSelectedDocIds.value.includes(doc.docId) && doc.processingStatus === 'ready')
                .map(doc => doc.docId)
        ));
        const allRagDocumentsSelected = computed(() => (
            safeRagDocuments.value.length > 0
            && safeRagDocuments.value.every(doc => safeRagSelectedDocIds.value.includes(doc.docId))
        ));

        const ragStatusLabel = (status) => ({
            uploading: '上传中',
            parsing: '解析中',
            chunking: '分块中',
            embedding: '向量写入',
            ready: '就绪',
            failed: '失败',
            skipped: '已跳过'
        }[status] || status || '--');

        const ragStatusIcon = (status) => ({
            uploading: 'fas fa-cloud-arrow-up',
            parsing: 'fas fa-file-lines',
            chunking: 'fas fa-scissors',
            embedding: 'fas fa-vector-square',
            ready: 'fas fa-circle-check',
            failed: 'fas fa-circle-xmark',
            skipped: 'fas fa-ban'
        }[status] || 'fas fa-circle-info');

        const scheduleRagDocumentPoll = () => {
            if (ragDocumentPollTimer) clearTimeout(ragDocumentPollTimer);
            ragDocumentPollTimer = null;
            if (workspaceMode.value !== 'evaluations' || ragTab.value !== 'documents') return;
            ragDocumentPollTimer = setTimeout(async () => {
                await Promise.all([loadRagDocuments(false), loadRagTasks()]);
                scheduleRagDocumentPoll();
            }, 4000);
        };

        const switchRagTab = async (tab) => {
            ragTab.value = tab;
            if (ragDocumentPollTimer) clearTimeout(ragDocumentPollTimer);
            ragDocumentPollTimer = null;
            if (evaluationPollTimer) clearTimeout(evaluationPollTimer);
            evaluationPollTimer = null;
            if (tab === 'documents') {
                await Promise.all([loadRagDocuments(), loadRagTasks()]);
                scheduleRagDocumentPoll();
            } else if (tab === 'evaluations') {
                await Promise.all([loadGoldenDatasets(), loadEvaluationRuns(), loadEvaluationMetadata()]);
                scheduleEvaluationPoll();
            }
        };

        const loadRagDocuments = async (showLoading = true) => {
            if (showLoading) ragDocumentsLoading.value = true;
            try {
                const page = await APP_API.loadRagDocuments(backendUrl.value, {
                    pageNum: 1,
                    pageSize: 50,
                    ...ragFilters.value
                });
                ragDocuments.value = safeArray(page.records);
                ragDocumentsTotal.value = page.total || 0;
                const liveIds = new Set(safeRagDocuments.value.map(doc => doc.docId));
                ragSelectedDocIds.value = safeRagSelectedDocIds.value.filter(id => liveIds.has(id));
            } catch (error) {
                ragDocuments.value = safeRagDocuments.value;
                ragSelectedDocIds.value = safeRagSelectedDocIds.value;
                showToast(error.message || '获取知识库文档失败');
            } finally {
                if (showLoading) ragDocumentsLoading.value = false;
            }
        };

        const loadRagTasks = async () => {
            try {
                ragTasks.value = safeArray(await APP_API.loadRagTasks(backendUrl.value));
            } catch (error) {
                ragTasks.value = safeRagTasks.value;
                console.warn('获取 RAG 任务失败:', error);
            }
        };

        const refreshRag = async () => {
            if (ragTab.value === 'evaluations') {
                await Promise.all([loadGoldenDatasets(), loadEvaluationRuns()]);
                if (selectedEvaluation.value) {
                    await loadEvaluationDetail(selectedEvaluation.value.id, false);
                }
                scheduleEvaluationPoll();
                return;
            }
            await Promise.all([loadRagDocuments(), loadRagTasks()]);
            scheduleRagDocumentPoll();
        };

        const handleRagUploadFile = async (event) => {
            const file = event.target.files?.[0];
            event.target.value = '';
            if (!file) return;
            ragUploadFile.value = file;
            if (!ragUploadTitle.value) {
                ragUploadTitle.value = file.name.replace(/\.[^.]+$/, '');
            }
            await submitRagUpload();
        };

        const submitRagUpload = async () => {
            if (ragUploading.value || !ragUploadFile.value) return;
            ragUploading.value = true;
            try {
                await APP_API.uploadRagDocument(backendUrl.value, ragUploadFile.value, {
                    title: ragUploadTitle.value,
                    tags: ragUploadTags.value
                });
                ragUploadFile.value = null;
                ragUploadTitle.value = '';
                ragUploadTags.value = '';
                await loadRagDocuments(false);
                showToast('文档已上传，后台处理中，默认不会启用', 'success');
                scheduleRagDocumentPoll();
            } catch (error) {
                showToast(error.message || '上传知识库文档失败');
            } finally {
                ragUploading.value = false;
            }
        };

        const toggleRagDocumentSelection = (docId) => {
            if (safeRagSelectedDocIds.value.includes(docId)) {
                ragSelectedDocIds.value = safeRagSelectedDocIds.value.filter(id => id !== docId);
            } else {
                ragSelectedDocIds.value = [...safeRagSelectedDocIds.value, docId];
            }
        };

        const toggleAllRagDocuments = () => {
            if (allRagDocumentsSelected.value) {
                ragSelectedDocIds.value = [];
            } else {
                ragSelectedDocIds.value = safeRagDocuments.value.map(doc => doc.docId);
            }
        };

        const setRagDocumentsEnabled = async (docIds, enabled) => {
            const ids = (Array.isArray(docIds) ? docIds : [docIds]).filter(Boolean);
            if (ids.length === 0) return;
            try {
                const result = await APP_API.updateRagDocumentStatus(backendUrl.value, ids, enabled);
                await loadRagDocuments(false);
                showToast(`${result.count || 0} 个文档已${enabled ? '启用' : '禁用'}`, 'success');
            } catch (error) {
                showToast(error.message || '更新启用状态失败');
            }
        };

        const confirmDeleteRagDocuments = (docIds) => {
            const ids = (Array.isArray(docIds) ? docIds : [docIds]).filter(Boolean);
            if (ids.length === 0) return;
            confirmTitle.value = '删除知识库文档';
            confirmMessage.value = `确定删除 ${ids.length} 个文档吗？对应 Milvus 向量会同步清理。`;
            confirmCallback = async () => {
                showConfirmDialog.value = false;
                confirmCallback = null;
                try {
                    await APP_API.deleteRagDocuments(backendUrl.value, ids);
                    ragSelectedDocIds.value = safeRagSelectedDocIds.value.filter(id => !ids.includes(id));
                    await loadRagDocuments(false);
                    showToast('文档已删除，向量清理任务已执行', 'success');
                } catch (error) {
                    showToast(error.message || '删除文档失败');
                }
            };
            showConfirmDialog.value = true;
        };

        const retryRagDocument = async (docId) => {
            try {
                await APP_API.retryRagDocument(backendUrl.value, docId);
                await loadRagDocuments(false);
                showToast('已重新触发处理任务', 'success');
                scheduleRagDocumentPoll();
            } catch (error) {
                showToast(error.message || '重试失败');
            }
        };

        const sendRagQuestion = async () => {
            const question = ragChatInput.value.trim();
            if (!question || ragChatLoading.value) return;
            const history = safeRagChatMessages.value.slice(-8).map(item => ({ role: item.role, content: item.content }));
            ragChatMessages.value = [
                ...safeRagChatMessages.value,
                { id: generateId(), role: 'user', content: question, timestamp: Date.now() }
            ];
            ragChatInput.value = '';
            ragChatLoading.value = true;
            const assistantMessage = {
                id: generateId(),
                role: 'assistant',
                content: '',
                sources: [],
                unknown: false,
                timestamp: Date.now()
            };
            ragChatMessages.value = [
                ...safeRagChatMessages.value,
                assistantMessage
            ];
            try {
                const result = await APP_API.askRagKnowledge(backendUrl.value, {
                    question,
                    messages: history,
                    callbacks: {
                        onText: (_delta, fullText) => {
                            assistantMessage.content = fullText;
                        },
                        onComplete: (payload) => {
                            assistantMessage.content = payload.answer || assistantMessage.content || '当前知识库中未找到相关内容';
                            assistantMessage.sources = safeArray(payload.sources);
                            assistantMessage.unknown = !!payload.unknown;
                        },
                        onError: (message) => {
                            if (message) console.warn('RAG 流式响应错误:', message);
                        }
                    }
                });
                assistantMessage.content = result.answer || assistantMessage.content || '当前知识库中未找到相关内容';
                assistantMessage.sources = safeArray(result.sources);
                assistantMessage.unknown = !!result.unknown;
            } catch (error) {
                showToast(error.message || '资料查询失败');
                ragChatMessages.value = safeRagChatMessages.value.filter(item => item.id !== assistantMessage.id);
            } finally {
                ragChatLoading.value = false;
            }
        };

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
            userDisplayName,
            userDisplayId,
            switchAuthMode,
            submitAuth,
            logout,
            workspaceMode,
            switchWorkspace,
            evaluationRuns,
            safeEvaluationRuns,
            evaluationLoading,
            evaluationMetadata,
            selectedEvaluation,
            goldenDatasets,
            safeGoldenDatasets,
            goldenDatasetsLoading,
            goldenDatasetUploading,
            selectedDatasetPreview,
            fixedEvaluationEndpoint,
            completedEvaluationCount,
            runningEvaluationCount,
            evaluationMetricOptions,
            evaluationMetricRows,
            evaluationCaseRows,
            effectiveEvaluationModel,
            evaluationView,
            evaluationFormMode,
            showEvaluationCreate,
            evaluationCreating,
            evaluationCreateError,
            evaluationCreateForm,
            refreshEvaluations,
            openEvaluationDetail,
            closeEvaluationDetail,
            openEvaluationCreate,
            openEvaluationResume,
            closeEvaluationCreate,
            handleEvaluationDataset,
            submitEvaluation,
            loadGoldenDatasets,
            previewGoldenDataset,
            confirmDeleteGoldenDataset,
            confirmDeleteEvaluation,
            exportEvaluationReport,
            formatEvaluationDate,
            formatScore,
            formatEvaluationProgress,
            evaluationProgressStyle,
            evaluationSampleProgressText,
            formatPercent,
            scoreWidth,
            stageHeight,
            statusLabel,
            statusIcon,
            ragTab,
            switchRagTab,
            ragDocuments,
            ragDocumentsTotal,
            ragDocumentsLoading,
            ragSelectedDocIds,
            ragFilters,
            ragUploadFile,
            ragUploadTitle,
            ragUploadTags,
            ragUploading,
            ragTasks,
            ragChatMessages,
            safeRagDocuments,
            safeRagSelectedDocIds,
            safeRagTasks,
            safeRagChatMessages,
            ragChatInput,
            ragChatLoading,
            readyRagDocumentCount,
            enabledRagDocumentCount,
            activeRagTaskCount,
            selectedReadyDocIds,
            allRagDocumentsSelected,
            ragStatusLabel,
            ragStatusIcon,
            refreshRag,
            handleRagUploadFile,
            submitRagUpload,
            toggleRagDocumentSelection,
            toggleAllRagDocuments,
            setRagDocumentsEnabled,
            confirmDeleteRagDocuments,
            retryRagDocument,
            sendRagQuestion,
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
            handleMessageKeydown,
            handleRagQuestionKeydown,
            handleRagFilterKeyup,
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
