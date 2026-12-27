// Pilihan "Bulan ini / Semua bulan" dan kaki daftar (jumlah baris + muat lebih banyak).
export function ScopeToggle({ list, label, testId }) {
  return (
    <div className="flex gap-1" data-testid={`${testId}-scope`}>
      {[["month", label], ["all", "Semua bulan"]].map(([k, l]) => (
        <button key={k} type="button" className={`tab-button ${list.scope === k ? "active" : ""}`}
          onClick={() => list.setScope(k)} data-testid={`${testId}-scope-${k}`}>{l}</button>
      ))}
    </div>
  );
}

export function ListFooter({ list, testId }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-[12px] text-[#6B6B73]" data-testid={`${testId}-footer`}>
      <span>{list.rows.length} baris ditampilkan{list.capped ? " (batas daftar). Pilih satu bulan untuk melihat yang lebih lama." : ""}</span>
      {list.more ? <button type="button" className="secondary-button" onClick={list.more} data-testid={`${testId}-more`}>Muat lebih banyak</button> : null}
    </div>
  );
}
