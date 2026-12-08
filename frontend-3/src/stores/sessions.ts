/**
 * Persisted chat sessions for the playground and agent chat. Stored per browser, not per
 * signed-in user or workspace.
 */
import { create } from "zustand";
import { persist } from "zustand/middleware";

import type { ChatSession, Message } from "@/types";

interface SessionState {
  sessions: ChatSession[];
  createSession: (type: ChatSession["type"], agentId?: string | null) => string;
  removeSession: (id: string) => void;
  renameSession: (id: string, title: string) => void;
  setConversationId: (id: string, conversationId: string | null) => void;
  appendMessage: (id: string, message: Message) => void;
  updateMessage: (
    id: string,
    messageId: string,
    patch: Partial<Message> | ((m: Message) => Partial<Message>),
  ) => void;
  clearMessages: (id: string) => void;
}

function newId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

const DEFAULT_TITLES = ["Agent session", "New session"];

export const useSessionStore = create<SessionState>()(
  persist(
    (set) => ({
      sessions: [],
      createSession: (type, agentId = null) => {
        const id = newId();
        const now = new Date().toISOString();
        const session: ChatSession = {
          id,
          type,
          agentId: agentId ?? null,
          title: type === "agent" ? "Agent session" : "New session",
          messages: [],
          conversationId: null,
          createdAt: now,
          updatedAt: now,
        };
        set((s) => ({ sessions: [session, ...s.sessions] }));
        return id;
      },
      removeSession: (id) => set((s) => ({ sessions: s.sessions.filter((x) => x.id !== id) })),
      renameSession: (id, title) =>
        set((s) => ({
          sessions: s.sessions.map((x) =>
            x.id === id ? { ...x, title, updatedAt: new Date().toISOString() } : x,
          ),
        })),
      setConversationId: (id, conversationId) =>
        set((s) => ({
          sessions: s.sessions.map((x) => (x.id === id ? { ...x, conversationId } : x)),
        })),
      appendMessage: (id, message) =>
        set((s) => ({
          sessions: s.sessions.map((x) => {
            if (x.id !== id) return x;
            const firstUser = message.role === "user" && !x.messages.some((m) => m.role === "user");
            const title =
              firstUser && DEFAULT_TITLES.includes(x.title)
                ? message.content.trim().slice(0, 48) || x.title
                : x.title;
            return {
              ...x,
              title,
              messages: [...x.messages, message],
              updatedAt: new Date().toISOString(),
            };
          }),
        })),
      updateMessage: (id, messageId, patch) =>
        set((s) => ({
          sessions: s.sessions.map((x) =>
            x.id !== id
              ? x
              : {
                  ...x,
                  messages: x.messages.map((m) =>
                    m.id === messageId
                      ? { ...m, ...(typeof patch === "function" ? patch(m) : patch) }
                      : m,
                  ),
                  updatedAt: new Date().toISOString(),
                },
          ),
        })),
      clearMessages: (id) =>
        set((s) => ({
          sessions: s.sessions.map((x) =>
            x.id === id ? { ...x, messages: [], conversationId: null } : x,
          ),
        })),
    }),
    { name: "chat-sessions" },
  ),
);
