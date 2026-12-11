import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import api, {
  authService,
  citizenService,
  invalidateClientCache,
} from "../api";
import {
  clearAuth,
  getToken,
  getUser,
  saveToken,
  saveUser,
} from "../auth";
import { getStoredCitizenId, setStoredCitizenId } from "../../utils/citizenStorage";

describe("api.js client cache & 401 session cleanup", () => {
  const originalAdapter = api.defaults.adapter;

  beforeEach(() => {
    clearAuth();
    localStorage.clear();
    invalidateClientCache();
  });

  afterEach(() => {
    api.defaults.adapter = originalAdapter;
    clearAuth();
    localStorage.clear();
    invalidateClientCache();
  });

  it("preserves clientCache hits when user metadata updates for the same active token", async () => {
    saveToken("token-abc");
    saveUser({ user_id: "u-1", email: "user@example.com", roles: ["ADMIN"] });

    const adapterSpy = vi.fn(async (config) => ({
      data: { user_id: "u-1", email: "user@example.com", citizen_id: "cit-1" },
      status: 200,
      statusText: "OK",
      headers: {},
      config,
    }));
    api.defaults.adapter = adapterSpy;

    const first = await authService.me();
    expect(first.data.citizen_id).toBe("cit-1");
    expect(adapterSpy).toHaveBeenCalledTimes(1);

    // Enrich stored user metadata with citizen_id for the SAME token
    saveUser({
      user_id: "u-1",
      email: "user@example.com",
      citizen_id: "cit-1",
      roles: ["ADMIN"],
    });

    // Subsequent /auth/me within TTL hits clientCache instead of dispatching a duplicate network call
    const second = await authService.me();
    expect(second.data.citizen_id).toBe("cit-1");
    expect(adapterSpy).toHaveBeenCalledTimes(1);
  });

  it("clears token, user, citizenId, and cache on 401 for an authenticated request", async () => {
    saveToken("expired-token");
    saveUser({ user_id: "u-1", email: "user@example.com", roles: ["ADMIN"] });
    setStoredCitizenId("cit-1");

    api.defaults.adapter = vi.fn(async (config) => {
      const err = new Error("Unauthorized");
      err.config = config;
      err.response = { status: 401, data: { detail: "Session expired" } };
      throw err;
    });

    await expect(citizenService.get("cit-1")).rejects.toThrow("Unauthorized");

    expect(getToken()).toBeNull();
    expect(getUser()).toBeNull();
    expect(getStoredCitizenId()).toBeNull();
  });
});
