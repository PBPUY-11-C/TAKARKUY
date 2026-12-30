#!/usr/bin/env bash
# Dipanggil harga.yml: menaruh perubahan data di branch harga-mingguan dan membuka satu pull request.
set -euo pipefail

report=$1
branch=harga-mingguan
email="41898282+github-actions[bot]@users.noreply.github.com"
title="feat(data): perbarui harga mingguan"
body=$(mktemp)
cat - "$report" > "$body" <<'BODY'
Dibuat otomatis oleh workflow **Harga mingguan**. Validasi data serta tes katalog dan planner sudah lolos sebelum pull request ini dibuka.

**Sebelum merge:**
1. Baca daftar di bawah, terutama yang bertanda ⚠️ dan yang janggal.
2. Tes lengkap (PostgreSQL) tidak jalan sendiri di pull request buatan bot. Klik **Approve workflows to run** di bagian bawah halaman ini, atau tutup lalu buka lagi pull request, dan tunggu hasilnya hijau.

Setelah merge, tes berjalan lagi, aplikasi di-deploy, dan harga masuk ke database saat server menyala. Jalankan ulang workflow akan menimpa branch ini, kecuali commit terakhirnya buatan orang.

BODY

gh auth setup-git
pr=$(gh pr list --head "$branch" --state open --json number --jq '.[0].number // empty')
if [ -n "$pr" ]; then
  git fetch --depth=1 origin "$branch"
  if [ "$(git log -1 --format=%ae FETCH_HEAD)" != "$email" ]; then
    echo "::warning::PR #$pr berisi commit buatan orang dan tidak ditimpa. Merge atau tutup dulu, lalu jalankan ulang."
    exit 0
  fi
fi

git config user.name "github-actions[bot]"
git config user.email "$email"
git switch -C "$branch"
git add -- data
git commit -m "$title"
git push --force origin "$branch"
if [ -n "$pr" ]; then
  gh pr edit "$pr" --body-file "$body"
elif ! gh pr create --base main --head "$branch" --title "$title" --body-file "$body"; then
  echo "::error::Branch $branch sudah didorong, tetapi PR gagal dibuat. Aktifkan Settings > Actions > General > Allow GitHub Actions to create and approve pull requests."
  exit 1
fi
