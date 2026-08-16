/**
 * API 调用封装
 * 封装所有后端 API 调用。当前系统使用固定用户 10000 / 李富贵，不再携带登录凭据。
 */

const FIXED_USER = { userId: '10000', username: '李富贵', isAnonymous: false };

const normalizeBackendUrl = (backendUrl) => (backendUrl || '').replace(/\/$/, '');

const authHeaders = (headers = {}) => {
    return { ...headers };
};

const jsonHeaders = () => authHeaders({
    'Content-Type': 'application/json',
    'Accept': 'application/json'
});

const safeArray = (value) => Array.isArray(value) ? value : [];

const parseJsonResponse = async (response, fallbackMessage) => {
    let result = null;
    try {
        result = await response.json();
    } catch (error) {
        result = null;
    }

    if (!response.ok) {
        const message = result?.message || fallbackMessage || `请求失败 (${response.status})`;
        throw new Error(message);
    }

    if (result && result.code !== undefined && result.code !== 200 && result.code !== 0) {
        throw new Error(result.message || fallbackMessage || '请求失败');
    }

    return result;
};

const getCurrentUser = async (backendUrl) => {
    return { ...FIXED_USER };
};

// ===== 通用业务接口 =====

// 测试后端连接
const testConnection = async (backendUrl) => {
    try {
        const baseUrl = normalizeBackendUrl(backendUrl);
        const response = await fetch(`${baseUrl}/health/live`, {
            method: 'GET',
            headers: { 'Accept': 'application/json' }
        });
        if (!response.ok) {
            throw new Error(`服务响应异常 (${response.status})`);
        }
        return { success: true };
    } catch (error) {
        return {
            success: false,
            error: '无法连接到后端服务，请确保后端在 ' + backendUrl + ' 运行'
        };
    }
};

// 创建会话
const createSession = async (backendUrl) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/session`, {
        method: 'POST',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '创建会话失败');
    return result.data;
};

// 加载会话列表
const loadChats = async (backendUrl) => {
    try {
        const baseUrl = normalizeBackendUrl(backendUrl);
        const response = await fetch(`${baseUrl}/api/v1/session/list`, {
            method: 'POST',
            headers: jsonHeaders(),
            body: JSON.stringify({ pageNum: 1, pageSize: 100 })
        });

        const result = await parseJsonResponse(response, '获取会话列表失败');
        if (result.data && result.data.records) {
            return result.data.records.map(item => ({
                id: item.conversationId,
                title: item.question
                    ? item.question.substring(0, 20) + (item.question.length > 20 ? '...' : '')
                    : '新对话',
                agentType: item.agentType,
                fileid: item.fileid,
                messages: []
            }));
        }
        return [];
    } catch (error) {
        console.error('加载会话列表失败:', error);
        return [];
    }
};

// 获取会话详情
const getChatDetail = async (backendUrl, chatId) => {
    try {
        const baseUrl = normalizeBackendUrl(backendUrl);
        const response = await fetch(`${baseUrl}/api/v1/session/detail`, {
            method: 'POST',
            headers: jsonHeaders(),
            body: JSON.stringify({ conversationId: chatId })
        });

        const result = await parseJsonResponse(response, '获取会话详情失败');
        return result.data || null;
    } catch (error) {
        console.error('获取会话详情失败:', error);
        return null;
    }
};

// 删除会话
const deleteChat = async (backendUrl, chatId) => {
    try {
        const baseUrl = normalizeBackendUrl(backendUrl);
        const response = await fetch(`${baseUrl}/api/v1/session/delete`, {
            method: 'POST',
            headers: jsonHeaders(),
            body: JSON.stringify({ conversationId: chatId })
        });

        const result = await parseJsonResponse(response, '删除会话失败');
        return {
            success: result.code === 200 || result.code === 0,
            message: result.message
        };
    } catch (error) {
        console.error('删除会话失败:', error);
        return {
            success: false,
            error: error.message
        };
    }
};

// 上传文件
const uploadFile = async (backendUrl, file) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const formData = new FormData();
    formData.append('file', file);

    const response = await fetch(`${baseUrl}/api/v1/file/upload`, {
        method: 'POST',
        headers: authHeaders(),
        body: formData
    });

    const result = await parseJsonResponse(response, '文件上传失败');
    if (result.data) {
        return {
            success: true,
            fileId: result.data.fileId
        };
    }
    throw new Error(result.message || '文件上传失败');
};

// 严格文件问答
const askFile = async (backendUrl, fileId, question, options = {}) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const callbacks = options.callbacks || {};
    const response = await fetch(`${baseUrl}/api/v1/file/ask`, {
        method: 'POST',
        headers: authHeaders({
            'Content-Type': 'application/json',
            'Accept': 'text/event-stream',
            'Cache-Control': 'no-cache'
        }),
        body: JSON.stringify({
            fileId,
            question,
            topK: options.topK || 5,
            returnContext: !!options.returnContext
        })
    });
    if (!response.ok) {
        let errorMsg = `文件问答失败 (${response.status})`;
        try {
            const errorBody = await response.json();
            errorMsg = errorBody?.message || errorMsg;
        } catch (error) {
            // Keep default message for non-JSON errors.
        }
        throw new Error(errorMsg);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    let answer = '';
    let finalPayload = null;

    const handleData = (dataStr) => {
        const trimmed = dataStr.trim();
        if (!trimmed || trimmed === STREAM_TYPES.DONE) return true;
        const data = JSON.parse(trimmed);
        if (data.type === STREAM_TYPES.TEXT && data.content) {
            answer += data.content;
            callbacks.onText?.(data.content, answer);
        } else if (data.type === STREAM_TYPES.THINKING && data.content) {
            callbacks.onThinking?.(data.content);
        } else if (data.type === STREAM_TYPES.ERROR) {
            callbacks.onError?.(data.content || '文件问答失败');
        } else if (data.type === STREAM_TYPES.COMPLETE) {
            finalPayload = {
                answer: data.answer || answer || '不知道',
                sources: safeArray(data.sources),
                unknown: !!data.unknown,
                fileId: data.fileId,
                fileName: data.fileName,
                question: data.question,
            };
            callbacks.onComplete?.(finalPayload);
        }
        return false;
    };

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let lineEndIndex;
        while ((lineEndIndex = buffer.indexOf('\n')) !== -1) {
            const line = buffer.substring(0, lineEndIndex);
            buffer = buffer.substring(lineEndIndex + 1);
            if (!line.startsWith('data: ')) continue;
            const shouldStop = handleData(line.slice(6));
            if (shouldStop) {
                return finalPayload || { answer: answer || '不知道', sources: [], unknown: !answer };
            }
        }
    }

    if (buffer.trim()) {
        const cleanBuffer = buffer.replace(/^data:\s*/, '');
        handleData(cleanBuffer);
    }

    return finalPayload || { answer: answer || '不知道', sources: [], unknown: !answer };
};

// ===== RAG 测评接口 =====

const loadRagEvaluations = async (backendUrl) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/evaluations/rag`, {
        method: 'GET',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '获取测评列表失败');
    return result.data || [];
};

const getRagEvaluationMetadata = async (backendUrl) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/evaluations/rag/metadata`, {
        method: 'GET',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '获取测评配置失败');
    return result.data;
};

const getRagEvaluationDetail = async (backendUrl, evaluationId) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/evaluations/rag/${encodeURIComponent(evaluationId)}`, {
        method: 'GET',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '获取测评详情失败');
    return result.data;
};

const createRagEvaluation = async (backendUrl, payload) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/evaluations/rag`, {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify(payload)
    });
    const result = await parseJsonResponse(response, '创建测评失败');
    return result.data;
};

const loadGoldenDatasets = async (backendUrl) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/datasets`, {
        method: 'GET',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '获取黄金数据集失败');
    return result.data || [];
};

const uploadGoldenDataset = async (backendUrl, file, name = '') => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const formData = new FormData();
    formData.append('file', file);
    if (name) formData.append('name', name);
    const response = await fetch(`${baseUrl}/api/v1/datasets/upload`, {
        method: 'POST',
        headers: authHeaders(),
        body: formData
    });
    const result = await parseJsonResponse(response, '上传黄金数据集失败');
    return result.data;
};

const previewGoldenDataset = async (backendUrl, datasetId, params = {}) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const query = new URLSearchParams();
    query.set('limit', params.limit || 20);
    query.set('offset', params.offset || 0);
    const response = await fetch(`${baseUrl}/api/v1/datasets/${encodeURIComponent(datasetId)}/preview?${query.toString()}`, {
        method: 'GET',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '预览黄金数据集失败');
    return result.data;
};

const deleteGoldenDataset = async (backendUrl, datasetId) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/datasets/${encodeURIComponent(datasetId)}`, {
        method: 'DELETE',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '删除黄金数据集失败');
    return result.data;
};

const loadEvaluationTasks = async (backendUrl) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/evaluations`, {
        method: 'GET',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '获取测评任务失败');
    return result.data || [];
};

const getEvaluationTaskDetail = async (backendUrl, evaluationId, params = {}) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const query = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
        if (value !== undefined && value !== null && value !== '') {
            query.set(key, value);
        }
    });
    const suffix = query.toString() ? `?${query.toString()}` : '';
    const response = await fetch(`${baseUrl}/api/v1/evaluations/${encodeURIComponent(evaluationId)}${suffix}`, {
        method: 'GET',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '获取测评详情失败');
    return result.data;
};

const createEvaluationTask = async (backendUrl, payload) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/evaluations`, {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify(payload)
    });
    const result = await parseJsonResponse(response, '创建测评任务失败');
    return result.data;
};

const resumeEvaluationTask = async (backendUrl, evaluationId, payload) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/evaluations/${encodeURIComponent(evaluationId)}/resume`, {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify(payload)
    });
    const result = await parseJsonResponse(response, '继续执行测评失败');
    return result.data;
};

const deleteEvaluationTask = async (backendUrl, evaluationId) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/evaluations/${encodeURIComponent(evaluationId)}`, {
        method: 'DELETE',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '删除测评任务失败');
    return result.data;
};

const getEvaluationReportUrl = (backendUrl, evaluationId, format = 'pdf') => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    return `${baseUrl}/api/v1/evaluations/${encodeURIComponent(evaluationId)}/report/export?format=${encodeURIComponent(format)}`;
};

// ===== RAG 知识库接口 =====

const loadRagDocuments = async (backendUrl, params = {}) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const query = new URLSearchParams();
    query.set('pageNum', params.pageNum || 1);
    query.set('pageSize', params.pageSize || 20);
    if (params.keyword) query.set('keyword', params.keyword);
    if (params.status) query.set('status', params.status);
    if (params.enabled !== undefined && params.enabled !== '') query.set('enabled', params.enabled);
    if (params.sortBy) query.set('sortBy', params.sortBy);
    if (params.sortOrder) query.set('sortOrder', params.sortOrder);
    if (params.includeVectorCount) query.set('includeVectorCount', 'true');
    const response = await fetch(`${baseUrl}/api/v1/rag/documents?${query.toString()}`, {
        method: 'GET',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '获取文档列表失败');
    const data = result.data || {};
    const records = safeArray(data.records || (Array.isArray(data) ? data : []));
    return {
        ...data,
        records,
        total: Number(data.total ?? records.length),
        current: Number(data.current ?? params.pageNum ?? 1),
        size: Number(data.size ?? params.pageSize ?? 20)
    };
};

const uploadRagDocument = async (backendUrl, file, metadata = {}) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const formData = new FormData();
    formData.append('file', file);
    if (metadata.title) formData.append('title', metadata.title);
    if (metadata.tags) formData.append('tags', metadata.tags);
    const response = await fetch(`${baseUrl}/api/v1/rag/documents`, {
        method: 'POST',
        headers: authHeaders(),
        body: formData
    });
    const result = await parseJsonResponse(response, '上传知识库文档失败');
    return result.data;
};

const updateRagDocumentStatus = async (backendUrl, docIds, enabled) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const first = Array.isArray(docIds) ? docIds[0] : docIds;
    const response = await fetch(`${baseUrl}/api/v1/rag/documents/${encodeURIComponent(first)}/status`, {
        method: 'PATCH',
        headers: jsonHeaders(),
        body: JSON.stringify({ docIds: Array.isArray(docIds) ? docIds : [docIds], enabled })
    });
    const result = await parseJsonResponse(response, '更新文档启用状态失败');
    return result.data;
};

const deleteRagDocuments = async (backendUrl, docIds) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const ids = Array.isArray(docIds) ? docIds : [docIds];
    const response = await fetch(`${baseUrl}/api/v1/rag/documents`, {
        method: 'DELETE',
        headers: jsonHeaders(),
        body: JSON.stringify({ docIds: ids })
    });
    const result = await parseJsonResponse(response, '删除文档失败');
    return result.data;
};

const retryRagDocument = async (backendUrl, docId) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/rag/documents/${encodeURIComponent(docId)}/retry`, {
        method: 'POST',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '重试文档处理失败');
    return result.data;
};

const askRagKnowledge = async (backendUrl, payload) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const { callbacks = {}, ...requestPayload } = payload;
    const response = await fetch(`${baseUrl}/api/v1/rag/chat`, {
        method: 'POST',
        headers: authHeaders({
            'Content-Type': 'application/json',
            'Accept': 'text/event-stream',
            'Cache-Control': 'no-cache'
        }),
        body: JSON.stringify(requestPayload)
    });
    if (!response.ok) {
        let errorMsg = `资料查询失败 (${response.status})`;
        try {
            const errorBody = await response.json();
            errorMsg = errorBody?.message || errorMsg;
        } catch (error) {
            // Keep the default message when the stream endpoint does not return JSON.
        }
        throw new Error(errorMsg);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    let answer = '';
    let finalPayload = null;

    const handleData = (dataStr) => {
        const trimmed = dataStr.trim();
        if (!trimmed || trimmed === STREAM_TYPES.DONE) return true;
        const data = JSON.parse(trimmed);
        if (data.type === STREAM_TYPES.TEXT && data.content) {
            answer += data.content;
            callbacks.onText?.(data.content, answer);
        } else if (data.type === STREAM_TYPES.THINKING && data.content) {
            callbacks.onThinking?.(data.content);
        } else if (data.type === STREAM_TYPES.ERROR) {
            callbacks.onError?.(data.content || '资料查询失败');
        } else if (data.type === STREAM_TYPES.COMPLETE) {
            finalPayload = {
                answer: data.answer || answer || '当前知识库中未找到相关内容',
                sources: safeArray(data.sources),
                unknown: !!data.unknown,
            };
            callbacks.onComplete?.(finalPayload);
        }
        return false;
    };

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let lineEndIndex;
        while ((lineEndIndex = buffer.indexOf('\n')) !== -1) {
            const line = buffer.substring(0, lineEndIndex);
            buffer = buffer.substring(lineEndIndex + 1);
            if (!line.startsWith('data: ')) continue;
            const shouldStop = handleData(line.slice(6));
            if (shouldStop) {
                return finalPayload || { answer: answer || '当前知识库中未找到相关内容', sources: [], unknown: !answer };
            }
        }
    }

    if (buffer.trim()) {
        const cleanBuffer = buffer.replace(/^data:\s*/, '');
        handleData(cleanBuffer);
    }

    return finalPayload || { answer: answer || '当前知识库中未找到相关内容', sources: [], unknown: !answer };
};

const loadRagTasks = async (backendUrl) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    const response = await fetch(`${baseUrl}/api/v1/rag/tasks`, {
        method: 'GET',
        headers: authHeaders({ 'Accept': 'application/json' })
    });
    const result = await parseJsonResponse(response, '获取 RAG 任务失败');
    const data = result.data;
    if (Array.isArray(data)) return data;
    if (Array.isArray(data?.records)) return data.records;
    if (Array.isArray(data?.tasks)) return data.tasks;
    return [];
};

// 能力前缀映射（前端根据选中Agent拼接前缀到用户消息前）
const CAPABILITY_PREFIX_MAP = {
    'chat': '',
    'ppt': '生成ppt: ',
    'deep': '深度研究: ',
    'skills': '',
    'file': '分析文档: ',
};

// 获取流式聊天 API URL（统一入口）
const getStreamChatUrl = (backendUrl) => {
    const baseUrl = normalizeBackendUrl(backendUrl);
    return `${baseUrl}/api/v1/chat`;
};

// 构建能力前缀消息
const buildPrefixedMessage = (message, agentType, hasFile) => {
    if (hasFile && !message) return '分析文档: 请帮我分析上传的文件';
    if (!message) return message;
    const prefix = CAPABILITY_PREFIX_MAP[agentType] || '';
    return prefix + message;
};

// 停止流式请求
const stopStream = async (backendUrl, conversationId) => {
    try {
        const baseUrl = normalizeBackendUrl(backendUrl);
        const response = await fetch(`${baseUrl}/api/v1/agent/stop`, {
            method: 'POST',
            headers: jsonHeaders(),
            body: JSON.stringify({ conversationId: conversationId })
        });
        return await parseJsonResponse(response, '停止请求失败');
    } catch (error) {
        console.warn('调用停止接口失败:', error);
        return null;
    }
};

// 导出 API 函数（用于非模块化环境）
window.APP_API = {
    authHeaders,
    getCurrentUser,
    testConnection,
    createSession,
    loadChats,
    getChatDetail,
    deleteChat,
    uploadFile,
    askFile,
    loadRagEvaluations,
    getRagEvaluationMetadata,
    getRagEvaluationDetail,
    createRagEvaluation,
    loadGoldenDatasets,
    uploadGoldenDataset,
    previewGoldenDataset,
    deleteGoldenDataset,
    loadEvaluationTasks,
    getEvaluationTaskDetail,
    createEvaluationTask,
    resumeEvaluationTask,
    deleteEvaluationTask,
    getEvaluationReportUrl,
    loadRagDocuments,
    uploadRagDocument,
    updateRagDocumentStatus,
    deleteRagDocuments,
    retryRagDocument,
    askRagKnowledge,
    loadRagTasks,
    getStreamChatUrl,
    buildPrefixedMessage,
    stopStream
};
