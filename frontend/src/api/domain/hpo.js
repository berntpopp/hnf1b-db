// src/api/domain/hpo.js — HPO autocomplete endpoints
import { apiClient } from '../transport';

/**
 * Search HPO terms by query string.
 * @param {string} query - Search query
 * @returns {Promise} Axios promise with HPO term suggestions
 */
export const searchHPOTerms = (query, limit = 10) =>
  apiClient.get('/ontology/hpo/autocomplete', { params: { q: query, limit } });
