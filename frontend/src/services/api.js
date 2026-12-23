import axios from 'axios';

const baseURL = import.meta.env.VITE_API_URL || '';

export const api = axios.create({
  baseURL,
  timeout: 20000,
});

export const fetchMetrics = () => api.get('/api/metrics').then((r) => r.data);
export const fetchShipments = (params) => api.get('/api/shipments', { params }).then((r) => r.data);
export const fetchShipmentDetail = (awb) => api.get(`/api/shipments/${awb}`).then((r) => r.data);
export const triggerSync = (payload = { max_pages: 1, per_page: 20 }) =>
  api.post('/api/sync', payload).then((r) => r.data);

export const fetchConversations = (params) => api.get('/api/conversations', { params }).then((r) => r.data);
export const fetchConversation = (id) => api.get(`/api/conversations/${id}`).then((r) => r.data);
export const startChat = (awb, language) =>
  api.post('/api/conversations/start', { awb, language: language || undefined }).then((r) => r.data);
export const sendCustomerMessage = (id, text) =>
  api.post(`/api/conversations/${id}/messages`, { text }).then((r) => r.data);

export const takeoverConversation = (id, operator) =>
  api.post(`/api/conversations/${id}/takeover`, { operator }).then((r) => r.data);
export const sendOperatorReply = (id, operator, text) =>
  api.post(`/api/conversations/${id}/operator-reply`, { operator, text }).then((r) => r.data);
export const resumeAI = (id) => api.post(`/api/conversations/${id}/resume-ai`).then((r) => r.data);
