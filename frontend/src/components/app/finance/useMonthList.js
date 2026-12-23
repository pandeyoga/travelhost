// useMonthList — daftar Keuangan (pengeluaran/invoice/kwitansi) yang mengikuti bulan terpilih, dengan "Muat lebih
// banyak". Dulu daftar mengabaikan periode dan terpotong diam-diam di 300 baris terbaru.
import { useCallback, useEffect, useState } from "react";
import apiClient from "@/services/apiClient";

const STEP = 100;
const MAX = 1000; // batas server

export default function useMonthList(path, period, errorText) {
  const [scope, setScope] = useState("month"); // month | all
  const [limit, setLimit] = useState(STEP);
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => { setLimit(STEP); }, [period, scope]);

  const load = useCallback(() => {
    setLoading(true);
    apiClient.get(path, { params: { limit, ...(scope === "month" ? { period } : {}) } })
      .then((r) => { setRows(Array.isArray(r.data) ? r.data : []); setError(null); })
      .catch(() => setError(errorText))
      .finally(() => setLoading(false));
  }, [path, period, scope, limit, errorText]);
  useEffect(() => { load(); }, [load]);

  return {
    rows, error, load, scope, setScope,
    loading: loading && rows.length === 0,
    more: rows.length >= limit && limit < MAX ? () => setLimit((n) => Math.min(n + STEP * 2, MAX)) : null,
    capped: rows.length >= MAX,
  };
}
