"""Vectorised Reed-Solomon codec over GF(2^8) implemented with NumPy.

Conventions match the defaults of the reedsolo package (primitive polynomial
0x11D, generator 2, first consecutive root alpha^0, coefficients stored highest
degree first), so codewords are interoperable and the test-suite cross-checks
both implementations.  Thousands of codewords are processed in parallel, which
keeps page-sized workloads (1500 x RS(255,191)) well below a second.
"""
from __future__ import annotations

import numpy as np

PRIM = 0x11D
EXP = np.zeros(1024, dtype=np.uint8)
LOG = np.zeros(256, dtype=np.int64)
_x = 1
for _i in range(255):
    EXP[_i] = _x
    LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= PRIM
EXP[255:510] = EXP[0:255]
# log(0) sentinel: every sum involving it lands in EXP[511:] which is zero, so
# EXP[LOG[a] + LOG[b]] is a branch-free GF multiplication.
LOG[0] = 511


def gf_mul(a, b):
    """Element-wise GF(2^8) multiplication."""
    return EXP[LOG[np.asarray(a, dtype=np.uint8)] + LOG[np.asarray(b, dtype=np.uint8)]]


def generator_poly(nsym: int) -> np.ndarray:
    g = np.array([1], dtype=np.uint8)
    for i in range(nsym):
        ng = np.zeros(len(g) + 1, dtype=np.uint8)
        ng[:-1] ^= g
        ng[1:] ^= gf_mul(g, np.full(len(g), EXP[i], dtype=np.uint8))
        g = ng
    return g


class RSCodec:
    """Systematic RS(n, n - nsym) codec working on 2-D arrays of codewords."""

    def __init__(self, nsym: int, n: int = 255):
        if not (0 < nsym < n <= 255):
            raise ValueError("invalid Reed-Solomon parameters")
        self.n = n
        self.nsym = nsym
        self.k = n - nsym
        self.gen = generator_poly(nsym)
        self._glog = LOG[self.gen[1:]][None, :]
        pos = np.arange(n)
        self._xlog = (n - 1 - pos) % 255
        self._xinvlog = (-(n - 1 - pos)) % 255

    # -- encoding ---------------------------------------------------------
    def encode(self, msgs) -> np.ndarray:
        msgs = np.ascontiguousarray(msgs, dtype=np.uint8)
        if msgs.ndim == 1:
            return self.encode(msgs[None])[0]
        if msgs.shape[1] != self.k:
            raise ValueError(f"expected {self.k} data bytes per codeword, got {msgs.shape[1]}")
        reg = np.zeros((msgs.shape[0], self.nsym), dtype=np.uint8)
        for j in range(self.k):
            fb = msgs[:, j] ^ reg[:, 0]
            reg[:, :-1] = reg[:, 1:]
            reg[:, -1] = 0
            reg ^= EXP[LOG[fb][:, None] + self._glog]
        return np.concatenate([msgs, reg], axis=1)

    # -- decoding ---------------------------------------------------------
    def syndromes(self, cws: np.ndarray) -> np.ndarray:
        S = np.zeros((cws.shape[0], self.nsym), dtype=np.uint8)
        al = np.arange(self.nsym)[None, :]
        for j in range(self.n):
            S = EXP[LOG[S] + al] ^ cws[:, j:j + 1]
        return S

    def decode(self, cws, chunk: int = 1024):
        """Correct codewords.

        Returns (data, n_corrected, ok).  For codewords that cannot be corrected
        ok is False and the received data bytes are returned unchanged.
        """
        cws = np.array(cws, dtype=np.uint8, copy=True)
        single = cws.ndim == 1
        if single:
            cws = cws[None]
        if cws.shape[1] != self.n:
            raise ValueError(f"expected codewords of {self.n} bytes")
        N = cws.shape[0]
        nerr = np.zeros(N, dtype=np.int64)
        ok = np.ones(N, dtype=bool)
        S = self.syndromes(cws)
        bad = np.flatnonzero(S.any(axis=1))
        for s in range(0, bad.size, chunk):
            idx = bad[s:s + chunk]
            fixed, cnt, good = self._correct(cws[idx], S[idx])
            cws[idx] = fixed
            nerr[idx] = cnt
            ok[idx] = good
        data = cws[:, :self.k]
        if single:
            return data[0], int(nerr[0]), bool(ok[0])
        return data, nerr, ok

    def _correct(self, cw: np.ndarray, S: np.ndarray):
        T = self.nsym
        t = T // 2
        M = cw.shape[0]
        logS = LOG[S]
        # Berlekamp-Massey, vectorised over all codewords.
        C = np.zeros((M, T + 1), dtype=np.uint8)
        C[:, 0] = 1
        B = C.copy()
        L = np.zeros(M, dtype=np.int64)
        m = np.ones(M, dtype=np.int64)
        b = np.ones(M, dtype=np.uint8)
        cols = np.arange(T + 1)[None, :]
        for r in range(T):
            d = np.bitwise_xor.reduce(EXP[LOG[C[:, :r + 1]] + logS[:, r::-1]], axis=1)
            nz = d != 0
            coef = EXP[(LOG[d] - LOG[b]) % 255]
            coef[~nz] = 0
            idx = cols - m[:, None]
            shifted = np.take_along_axis(B, np.clip(idx, 0, T), axis=1)
            shifted[idx < 0] = 0
            newC = C ^ EXP[LOG[coef][:, None] + LOG[shifted]]
            upd = nz & (2 * L <= r)
            B = np.where(upd[:, None], C, B)
            L = np.where(upd, r + 1 - L, L)
            b = np.where(upd, d, b)
            C = newC
            m = np.where(upd, 1, m + 1)
        valid = L <= t
        lmax = int(L[valid].max()) if valid.any() else 0
        n = self.n
        xinv = self._xinvlog
        # Chien search: roots of the error locator.
        val = np.zeros((M, n), dtype=np.uint8)
        for i in range(lmax + 1):
            val ^= EXP[LOG[C[:, i]][:, None] + ((i * xinv) % 255)[None, :]]
        roots = val == 0
        valid &= roots.sum(axis=1) == L
        # Forney: error evaluator and magnitudes.
        om = np.zeros((M, lmax + 1), dtype=np.uint8)
        for kk in range(lmax + 1):
            om[:, kk] = np.bitwise_xor.reduce(EXP[LOG[C[:, :kk + 1]] + logS[:, kk::-1]], axis=1)
        omv = np.zeros((M, n), dtype=np.uint8)
        lpv = np.zeros((M, n), dtype=np.uint8)
        for kk in range(lmax + 1):
            omv ^= EXP[LOG[om[:, kk]][:, None] + ((kk * xinv) % 255)[None, :]]
        for i in range(1, lmax + 1, 2):
            lpv ^= EXP[LOG[C[:, i]][:, None] + (((i - 1) * xinv) % 255)[None, :]]
        valid &= ~(roots & (lpv == 0)).any(axis=1)
        e = EXP[(self._xlog[None, :] + LOG[omv] - LOG[lpv]) % 255]
        e[omv == 0] = 0
        mask = roots & valid[:, None]
        out = cw.copy()
        out[mask] ^= e[mask]
        if valid.any():
            vi = np.flatnonzero(valid)
            S2 = self.syndromes(out[vi])
            valid[vi[S2.any(axis=1)]] = False
        out[~valid] = cw[~valid]
        return out, np.where(valid, L, 0), valid
