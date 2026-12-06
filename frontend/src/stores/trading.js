import { defineStore } from 'pinia'
import api from '../api'

export const useTradingStore = defineStore('trading', {
  state: () => ({
    currentStock: null,
    records: [],
    loading: false
  }),
  actions: {
    setCurrentStock(stock) {
      this.currentStock = stock
    },
    async loadRecords() {
      const data = await api('/api/trading/records')
      if (!data.error) {
        this.records = data.records || []
      }
      return data
    },
    async saveRecords(records) {
      return await api('/api/trading/records', {
        method: 'POST',
        body: JSON.stringify({ records })
      })
    }
  }
})
