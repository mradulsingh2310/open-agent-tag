# Strike UI — Webapp & Electron App Plan

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [Monorepo Structure](#2-monorepo-structure)
3. [Technology Stack](#3-technology-stack)
4. [Shared Package (`@strike/shared`)](#4-shared-package-strikeshared)
5. [Web App (`@strike/web`)](#5-web-app-strikeweb)
6. [Electron App (`@strike/desktop`)](#6-electron-app-strikedesktop)
7. [Python Backend API Layer](#7-python-backend-api-layer)
8. [AI SDK Integration & Streaming Protocol](#8-ai-sdk-integration--streaming-protocol)
9. [Authentication (JumpCloud OIDC)](#9-authentication-jumpcloud-oidc)
10. [Real-time Streaming & Sub-agent Visibility](#10-real-time-streaming--sub-agent-visibility)
11. [Database & Persistence](#11-database--persistence)
12. [Session Management & Subprocess Pool](#12-session-management--subprocess-pool)
13. [Unified Conversations (Slack <-> Web)](#13-unified-conversations-slack---web)
14. [Feature Breakdown](#14-feature-breakdown)
15. [MVP Scope & Phasing](#15-mvp-scope--phasing)
16. [Development Workflow](#16-development-workflow)
17. [Deployment](#17-deployment)
18. [Resolved Decisions](#18-resolved-decisions)
19. [Future Work](#19-future-work)

---

## 1. Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        CLIENTS                                  │
│                                                                 │
│  ┌──────────────┐     ┌──────────────────┐     ┌─────────────┐  │
│  │  Next.js Web │     │  Electron (macOS)│     │  Slack Bot  │  │
│  │  (Vercel)    │     │  (BrowserWindow) │     │  (existing) │  │
│  └──────┬───────┘     └────────┬─────────┘     └──────┬──────┘  │
│         │                      │                      │         │
│         │    ┌─────────────────┘                      │         │
│         │    │  (loads same React app)                │         │
│         ▼    ▼                                        │         │
│  ┌───────────────────┐                                │         │
│  │  @strike/shared   │                                │         │
│  │  (React components│                                │         │
│  │   hooks, types,   │                                │         │
│  │   API client)     │                                │         │
│  └────────┬──────────┘                                │         │
│           │                                           │         │
└───────────┼───────────────────────────────────────────┼─────────┘
            │           SSE (AI SDK Data Stream)        │
            ▼                                           ▼
┌─────────────────────────────────────────────────────────────────┐
│                    PYTHON BACKEND (FastAPI)                     │
│                                                                 │
│  ┌──────────────┐  ┌──────────────┐  ┌─────────────────────┐    │
│  │  /api/chat   │  │  /api/agents │  │  /api/conversations │    │
│  │  (SSE stream)│  │  (status)    │  │  (CRUD)             │    │
│  └──────┬───────┘  └──────┬───────┘  └──────────┬──────────┘    │
│         │                 │                     │               │
│         ▼                 ▼                     ▼               │
│  ┌─────────────────────────────────────────────────────────┐    │
│  │           Existing Strike Core                          │    │
│  │  (Agents, Tools, Services, Claude SDK, MCP Server)      │    │
│  └─────────────────────────────────────────────────────────┘    │
│                                                                 │
│  Connected to: Slack, Confluence, GitHub, Figma, Grafana, etc.  │
└─────────────────────────────────────────────────────────────────┘
```

### Key Architectural Decisions

- **Python backend stays as-is.** The existing `strike/` Python code remains the core. New FastAPI API routes are added to expose its functionality over HTTP/SSE.
- **Shared React library.** All UI components, hooks, types, and API clients live in `@strike/shared`. Both the Next.js webapp and the Electron app import from this package.
- **Electron wraps the same React app.** The Electron app loads the React app in a `BrowserWindow`. It does NOT load the deployed Next.js URL — it bundles the React code directly, enabling offline capability and native features.
- **SSE for streaming.** The Python backend streams AI responses using Server-Sent Events in the Vercel AI SDK Data Stream protocol, enabling native `useChat` hook integration.

---

## 2. Monorepo Structure

The JS/TS monorepo lives as a **sibling folder** next to the existing `strike/` Python code:

```
zeus_backend/strike/                  # Git repo root
├── strike/                           # Python backend (EXISTING - untouched)
│   ├── agents/
│   ├── handlers/
│   ├── services/
│   ├── tools/
│   ├── common/
│   ├── prompts/
│   ├── proxy/
│   ├── infra/
│   └── main.py
│
├── strike-ui/                        # NEW: JS/TS monorepo (pnpm workspace)
│   ├── pnpm-workspace.yaml
│   ├── package.json                  # Root workspace config
│   ├── tsconfig.base.json            # Shared TS config
│   ├── .eslintrc.js
│   ├── .prettierrc
│   │
│   ├── packages/
│   │   ├── shared/                   # @strike/shared
│   │   │   ├── package.json
│   │   │   ├── tsconfig.json
│   │   │   ├── src/
│   │   │   │   ├── components/       # All shared React components
│   │   │   │   │   ├── ai-elements/  # Vercel AI SDK Elements (installed here)
│   │   │   │   │   ├── chat/         # Chat-specific composed components
│   │   │   │   │   ├── layout/       # Sidebar, header, panels
│   │   │   │   │   ├── diff/         # Monaco diff viewer
│   │   │   │   │   └── ui/           # shadcn/ui base components
│   │   │   │   ├── hooks/            # Custom React hooks
│   │   │   │   │   ├── use-strike-chat.ts
│   │   │   │   │   ├── use-auth.ts
│   │   │   │   │   ├── use-agent-status.ts
│   │   │   │   │   └── use-theme.ts
│   │   │   │   ├── lib/              # API client, utilities
│   │   │   │   │   ├── api-client.ts
│   │   │   │   │   ├── strike-transport.ts  # Custom AI SDK transport
│   │   │   │   │   └── utils.ts
│   │   │   │   ├── types/            # Shared TypeScript types
│   │   │   │   │   ├── messages.ts
│   │   │   │   │   ├── agents.ts
│   │   │   │   │   ├── conversations.ts
│   │   │   │   │   └── api.ts
│   │   │   │   ├── stores/           # Zustand stores
│   │   │   │   │   ├── auth-store.ts
│   │   │   │   │   ├── chat-store.ts
│   │   │   │   │   └── agent-store.ts
│   │   │   │   └── index.ts          # Barrel export
│   │   │   └── tailwind.config.ts    # Shared Tailwind config/preset
│   │   │
│   │   ├── web/                      # @strike/web (Next.js app)
│   │   │   ├── package.json
│   │   │   ├── tsconfig.json
│   │   │   ├── next.config.ts
│   │   │   ├── tailwind.config.ts    # Extends shared preset
│   │   │   ├── app/
│   │   │   │   ├── layout.tsx
│   │   │   │   ├── page.tsx
│   │   │   │   ├── (auth)/
│   │   │   │   │   ├── login/page.tsx
│   │   │   │   │   └── callback/page.tsx
│   │   │   │   ├── (app)/
│   │   │   │   │   ├── layout.tsx     # Authenticated layout with sidebar
│   │   │   │   │   ├── chat/
│   │   │   │   │   │   ├── page.tsx   # New chat
│   │   │   │   │   │   └── [id]/page.tsx  # Existing conversation
│   │   │   │   │   ├── changelog/
│   │   │   │   │   ├── features/
│   │   │   │   │   └── settings/
│   │   │   │   └── api/               # Next.js API routes (proxy/auth only)
│   │   │   │       └── auth/
│   │   │   │           └── [...nextauth]/route.ts
│   │   │   ├── public/
│   │   │   └── middleware.ts          # Auth middleware
│   │   │
│   │   └── desktop/                  # @strike/desktop (Electron app)
│   │       ├── package.json
│   │       ├── tsconfig.json
│   │       ├── electron/
│   │       │   ├── main.ts           # Electron main process
│   │       │   ├── preload.ts        # Preload script
│   │       │   └── ipc/              # IPC handlers (notifications, etc.)
│   │       ├── src/                   # Electron renderer (React app)
│   │       │   ├── App.tsx
│   │       │   ├── main.tsx          # React entry point
│   │       │   └── pages/            # Mirrors web app pages
│   │       ├── vite.config.ts        # Vite for bundling renderer
│   │       ├── electron-builder.yml  # Build/packaging config
│   │       └── resources/            # App icons, etc.
│
├── pyproject.toml                    # Python project config (EXISTING)
├── Dockerfile                        # (EXISTING)
└── README.md
```

### pnpm Workspace Configuration

```yaml
# strike-ui/pnpm-workspace.yaml
packages:
  - 'packages/*'
```

### Why This Structure?

- **Separation of concerns:** Python code and JS/TS code don't interfere with each other's dependency management.
- **pnpm workspaces:** `@strike/shared` is linked to both `@strike/web` and `@strike/desktop` via pnpm workspace protocol — changes are instantly reflected.
- **Independent CI/CD:** The Python backend and JS/TS frontend can have separate CI pipelines.

---

## 3. Technology Stack

| Layer | Technology | Version | Purpose |
|-------|-----------|---------|---------|
| **Web Framework** | Next.js | 15.x | App Router, SSR, API routes for auth |
| **React** | React | 19.x | UI library (required by AI Elements) |
| **Styling** | Tailwind CSS | 4.x | Utility-first CSS (required by AI Elements) |
| **UI Components** | shadcn/ui | latest | Base component library |
| **AI Components** | AI Elements | latest | Pre-built AI-native UI components |
| **AI SDK** | Vercel AI SDK | 5.x | `useChat` hook, streaming, transport |
| **State Management** | Zustand | 5.x | Client-side state |
| **Auth** | NextAuth.js v5 | 5.x (beta) | JumpCloud OIDC integration |
| **Desktop** | Electron | 35.x | macOS desktop app |
| **Desktop Build** | electron-builder | latest | DMG/notarized packaging |
| **Desktop Bundler** | Vite | 6.x | Bundles Electron renderer process |
| **Code Viewer** | Monaco Editor | latest | Diff viewer for file changes |
| **Package Manager** | pnpm | 10.x | Fast, disk-efficient monorepo management |
| **TypeScript** | TypeScript | 5.x | Type safety across all packages |
| **Linting** | ESLint + Prettier | latest | Code quality |
| **Backend API** | FastAPI | existing | Python backend API layer |
| **Streaming** | SSE | - | Server-Sent Events for AI SDK protocol |

---

## 4. Shared Package (`@strike/shared`)

### What Gets Shared

Everything that can be reused between web and desktop:

#### Components

```
@strike/shared/components/
├── ai-elements/          # Installed via `pnpm dlx ai-elements@latest add <component>`
│   ├── message.tsx       # Chat message bubbles
│   ├── attachments.tsx   # File attachment display
│   ├── chain-of-thought.tsx
│   ├── reasoning.tsx     # Reasoning/thinking display
│   ├── code-block.tsx    # Syntax-highlighted code
│   ├── file-tree.tsx     # File tree view
│   ├── sources.tsx       # Source citations
│   ├── plan.tsx          # Agent plan display
│   ├── task.tsx          # Task progress
│   ├── prompt-input.tsx  # Chat input with attachments
│   └── tool.tsx          # Tool invocation display
│
├── chat/                 # Composed chat components
│   ├── ChatContainer.tsx        # Full chat interface
│   ├── ChatMessageList.tsx      # Scrollable message list
│   ├── ChatInput.tsx            # Input with file upload
│   ├── AgentStatusPanel.tsx     # Sub-agent progress view
│   └── DiffViewer.tsx           # Monaco-based diff viewer
│
├── layout/               # Layout components
│   ├── Sidebar.tsx
│   ├── Header.tsx
│   ├── ConversationList.tsx
│   └── AppShell.tsx
│
└── ui/                   # shadcn/ui base (button, input, dialog, etc.)
```

#### Hooks

```typescript
// @strike/shared/hooks/use-strike-chat.ts
// Wraps AI SDK's useChat with Strike-specific configuration
export function useStrikeChat(conversationId?: string) {
  const { token } = useAuth();

  return useChat({
    transport: new DefaultChatTransport({
      api: `${getApiBaseUrl()}/api/chat`,
      headers: () => ({
        Authorization: `Bearer ${token}`,
      }),
      body: () => ({
        conversationId,
      }),
    }),
    onData: (data) => {
      // Handle custom data parts (agent-status, file-diff, etc.)
      handleStrikeDataPart(data);
    },
  });
}
```

```typescript
// @strike/shared/hooks/use-agent-status.ts
// SSE connection for real-time sub-agent status
export function useAgentStatus(conversationId: string) {
  // Returns: agents[], currentAgent, fileChanges[], status
}
```

```typescript
// @strike/shared/hooks/use-auth.ts
// Wraps auth state, works in both web (NextAuth) and desktop (stored token)
export function useAuth() {
  // Returns: user, token, isAuthenticated, login, logout
}
```

#### Types

```typescript
// @strike/shared/types/messages.ts
export interface StrikeMessage {
  id: string;
  role: 'user' | 'assistant';
  parts: StrikeMessagePart[];
  metadata?: StrikeMessageMetadata;
}

export interface StrikeMessageMetadata {
  agentName?: string;
  toolsUsed?: string[];
  sources?: StrikeSource[];
  tokensUsed?: number;
}

// @strike/shared/types/agents.ts
export interface AgentStatus {
  id: string;
  name: string;           // e.g., "code-explorer", "coding-agent"
  status: 'queued' | 'thinking' | 'tool-calling' | 'writing' | 'done' | 'error';
  currentTool?: string;
  fileChanges?: FileDiff[];
  progress?: string;       // Human-readable progress message
}

export interface FileDiff {
  path: string;
  oldContent: string;
  newContent: string;
  status: 'added' | 'modified' | 'deleted';
}
```

#### API Client

```typescript
// @strike/shared/lib/api-client.ts
export class StrikeApiClient {
  constructor(private baseUrl: string, private getToken: () => string) {}

  async getConversations(): Promise<Conversation[]> { ... }
  async getConversation(id: string): Promise<Conversation> { ... }
  async deleteConversation(id: string): Promise<void> { ... }
  async getAgentStatus(conversationId: string): Promise<AgentStatus[]> { ... }
  // etc.
}
```

#### Zustand Stores

```typescript
// @strike/shared/stores/chat-store.ts
export const useChatStore = create<ChatState>((set) => ({
  conversations: [],
  activeConversationId: null,
  setActiveConversation: (id) => set({ activeConversationId: id }),
  // ...
}));
```

### How the Shared Package Works

The shared package is consumed directly via pnpm workspace linking + TypeScript path aliases (no build step needed for shared).

```json
// packages/shared/package.json
{
  "name": "@strike/shared",
  "main": "./src/index.ts",
  "types": "./src/index.ts",
  "exports": {
    ".": "./src/index.ts",
    "./components/*": "./src/components/*",
    "./hooks/*": "./src/hooks/*",
    "./types/*": "./src/types/*",
    "./stores/*": "./src/stores/*",
    "./lib/*": "./src/lib/*"
  },
  "peerDependencies": {
    "react": "^19.0.0",
    "react-dom": "^19.0.0"
  }
}
```

Both `@strike/web` and `@strike/desktop` reference it:

```json
// packages/web/package.json & packages/desktop/package.json
{
  "dependencies": {
    "@strike/shared": "workspace:*"
  }
}
```

Next.js `next.config.ts` transpiles the shared package:

```typescript
// packages/web/next.config.ts
const nextConfig = {
  transpilePackages: ['@strike/shared'],
};
```

Vite (Electron renderer) resolves it via pnpm workspace linking (works out of the box).

---

## 5. Web App (`@strike/web`)

### Next.js App Router Structure

```
app/
├── layout.tsx                    # Root layout (providers, theme)
├── page.tsx                      # Landing/redirect to /chat
├── globals.css                   # Tailwind imports
│
├── (auth)/                       # Auth routes (no sidebar)
│   ├── login/page.tsx            # JumpCloud OIDC login page
│   └── callback/page.tsx         # OIDC callback handler
│
├── (app)/                        # Authenticated routes (with sidebar)
│   ├── layout.tsx                # AppShell with sidebar
│   ├── chat/
│   │   ├── page.tsx              # New chat
│   │   └── [id]/page.tsx         # Existing conversation
│   ├── changelog/                # (Future) Changelog feature
│   ├── features/                 # (Future) Feature implementation view
│   └── settings/
│       └── page.tsx              # User settings
│
├── api/                          # Next.js API routes
│   └── auth/
│       └── [...nextauth]/route.ts  # NextAuth.js handler
│
└── middleware.ts                 # Auth check, redirect unauthenticated users
```

### Key Web App Responsibilities

1. **Authentication:** Handles JumpCloud OIDC via NextAuth.js. Stores JWT tokens.
2. **Routing:** Provides URL-based navigation (`/chat`, `/chat/:id`, etc.).
3. **SSR/SEO:** Server-side renders non-sensitive pages if needed.
4. **API Proxy (optional):** Can proxy requests to the Python backend to avoid CORS issues.

### What the Web App Does NOT Do

- No AI SDK backend route handlers. The Python backend handles ALL AI logic.
- No server-side AI processing. All AI streaming goes directly from browser to Python backend via SSE.

---

## 6. Electron App (`@strike/desktop`)

### Architecture

```
┌──────────────────────────────────────────┐
│              Electron Main Process       │
│  ┌────────────────────────────────────┐  │
│  │  main.ts                          │  │
│  │  - Creates BrowserWindow          │  │
│  │  - Manages app lifecycle          │  │
│  │  - Handles native notifications   │  │
│  │  - System tray (future)           │  │
│  │  - Auto-updater (future)          │  │
│  └────────────┬───────────────────────┘  │
│               │ IPC                      │
│  ┌────────────▼───────────────────────┐  │
│  │  preload.ts                       │  │
│  │  - Exposes safe APIs to renderer  │  │
│  │  - contextBridge for IPC          │  │
│  └────────────┬───────────────────────┘  │
│               │                          │
│  ┌────────────▼───────────────────────┐  │
│  │  Renderer Process (Vite + React)  │  │
│  │  - Same React components as web   │  │
│  │  - @strike/shared imported        │  │
│  │  - React Router for navigation    │  │
│  │  - Connects directly to Python    │  │
│  │    backend via SSE                │  │
│  └────────────────────────────────────┘  │
└──────────────────────────────────────────┘
```

### Key Differences from Web App

| Aspect | Web App (Next.js) | Desktop (Electron) |
|--------|-------------------|-------------------|
| Routing | Next.js App Router (file-based) | React Router (client-side) |
| Auth | NextAuth.js (server-side sessions) | Token stored in Electron `safeStorage` |
| Bundler | Next.js (Webpack/Turbopack) | Vite |
| SSR | Yes (optional) | No (purely client-side) |
| Native features | None | Notifications, app lifecycle |
| Distribution | Vercel deployment | DMG / Mac App Store |

### Electron Main Process (`electron/main.ts`)

```typescript
import { app, BrowserWindow, Notification } from 'electron';
import path from 'path';

function createWindow() {
  const win = new BrowserWindow({
    width: 1200,
    height: 800,
    titleBarStyle: 'hiddenInset', // macOS native title bar
    trafficLightPosition: { x: 16, y: 16 },
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  // In development, load from Vite dev server
  if (process.env.NODE_ENV === 'development') {
    win.loadURL('http://localhost:5173');
  } else {
    // In production, load the bundled app
    win.loadFile(path.join(__dirname, '../renderer/index.html'));
  }
}

// macOS: show notification when long-running task completes
export function showNotification(title: string, body: string) {
  new Notification({ title, body }).show();
}

app.whenReady().then(createWindow);

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) createWindow();
});
```

### Electron Renderer

The Electron renderer is essentially the same React app as the web, but:

1. Uses **React Router** instead of Next.js App Router
2. Uses **Vite** for bundling instead of Next.js
3. Imports everything from `@strike/shared`

```typescript
// packages/desktop/src/App.tsx
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { AppShell, ChatContainer, ConversationList } from '@strike/shared';
import { AuthProvider } from '@strike/shared/hooks/use-auth';

export default function App() {
  return (
    <AuthProvider mode="desktop">
      <BrowserRouter>
        <AppShell>
          <Routes>
            <Route path="/" element={<ChatPage />} />
            <Route path="/chat/:id" element={<ChatPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Routes>
        </AppShell>
      </BrowserRouter>
    </AuthProvider>
  );
}
```

### Building & Packaging

Using `electron-builder` for creating DMGs:

```yaml
# packages/desktop/electron-builder.yml
appId: com.strike.desktop
productName: Strike
mac:
  category: public.app-category.developer-tools
  target:
    - dmg
    - zip
  icon: resources/icon.icns
  hardenedRuntime: true
  entitlements: resources/entitlements.mac.plist
  notarize:
    teamId: YOUR_TEAM_ID
dmg:
  background: resources/dmg-background.png
  contents:
    - x: 130
      y: 220
    - x: 410
      y: 220
      type: link
      path: /Applications
```

---

## 7. Python Backend API Layer

### Current State

The Python backend currently has:
- **Slack Socket Mode** as the only entry point (no HTTP API for chat)
- **aiohttp health server** at `strike/infra/health.py` (used for ECS health checks + webhook receiver)
- **Embedded proxy** at `strike/proxy/` (Anthropic-to-OpenAI translation for NVIDIA NIM)

### Process Architecture

The new FastAPI API server runs **in the same process** as the Slack Socket Mode listener, as an asyncio task:

```python
# strike/main.py (simplified)
async def main():
    # Existing services
    slack_handler = await start_slack_socket_mode()
    health_server = await start_health_server(port=8080)

    # NEW: Start uvicorn as an asyncio task alongside Slack
    api_server = await start_api_server(port=8000)

    # All three run concurrently in the same event loop
    await asyncio.gather(slack_handler, health_server, api_server)

async def start_api_server(port: int):
    """Start uvicorn as an asyncio task (not subprocess)."""
    from strike.api.app import app
    config = uvicorn.Config(app, host="0.0.0.0", port=port)
    server = uvicorn.Server(config)
    await server.serve()
```

**Key design principle:** The FastAPI app is a standalone module (`strike/api/`) so it can trivially become its own entrypoint (`uvicorn strike.api.app:app`) when splitting into a separate ECS service later. No code changes needed — just a different `CMD` in the Dockerfile.

### What Needs to Be Built

A new FastAPI router module (`strike/api/`) that exposes the same capabilities available via Slack over HTTP/SSE. All routes are versioned under `/api/v1/`:

```
strike/api/
├── __init__.py
├── app.py                  # FastAPI app setup, CORS, middleware, versioned router mount
├── routes/
│   ├── __init__.py
│   ├── chat.py             # POST /api/v1/chat — SSE stream (AI SDK protocol)
│   ├── conversations.py    # GET/POST/DELETE /api/v1/conversations
│   ├── agents.py           # GET /api/v1/agents/:id/status — SSE stream
│   └── auth.py             # POST /api/v1/auth/verify — token verification
├── middleware/
│   ├── __init__.py
│   └── auth.py             # JumpCloud JWT verification middleware
├── streaming/
│   ├── __init__.py
│   └── ai_sdk_protocol.py  # SSE formatter for AI SDK Data Stream protocol
└── schemas/
    ├── __init__.py
    └── messages.py          # Pydantic models for API request/response
```

> **API versioning:** All routes are mounted under `/api/v1/`. The router is mounted in `app.py` as `app.include_router(v1_router, prefix="/api/v1")`. When v2 is needed, add a new router without breaking existing clients.

### API Endpoints

#### `POST /api/v1/chat` — Main Chat Endpoint (SSE Stream)

This is the primary endpoint that the AI SDK `useChat` hook connects to.

**Request:**
```json
{
  "messages": [
    { "id": "msg_1", "role": "user", "parts": [{ "type": "text", "text": "What does the auth module do?" }] }
  ],
  "conversationId": "conv_123"
}
```

**Response:** SSE stream following AI SDK Data Stream protocol (see Section 8).

**Implementation approach:**
- Receives the user message
- Creates/resumes a Claude agent session (similar to how `strike/handlers/agent.py` works)
- Streams back responses using the AI SDK Data Stream protocol
- Includes custom `data-*` parts for agent status, file diffs, etc.

#### `GET /api/v1/conversations` — List Conversations

Returns all conversations for the authenticated user.

#### `GET /api/v1/conversations/:id` — Get Conversation

Returns a single conversation with message history.

#### `DELETE /api/v1/conversations/:id` — Delete Conversation

#### `GET /api/v1/agents/:conversationId/status` — Agent Status (SSE Stream)

Real-time SSE stream of sub-agent activity for a conversation.

#### `POST /api/v1/auth/verify` — Verify JWT Token

Verifies a JumpCloud OIDC JWT token and returns user info.

### Integration with Existing Code

The new API layer reuses the existing Strike core:

```python
# strike/api/routes/chat.py
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from strike.agents.session import create_session
from strike.api.streaming.ai_sdk_protocol import AISDKStreamFormatter

router = APIRouter()

@router.post("/chat")  # Mounted under /api/v1 prefix in app.py
async def chat(request: Request):
    body = await request.json()
    messages = body["messages"]
    conversation_id = body.get("conversationId")

    # Create/resume agent session (adapted from handlers/agent.py)
    session = await create_session(
        conversation_id=conversation_id,
        # ... same services as Slack handler gets
    )

    # Stream response in AI SDK format
    formatter = AISDKStreamFormatter()

    async def event_generator():
        async for event in session.stream(messages[-1]):
            yield formatter.format(event)
        yield formatter.finish()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "x-vercel-ai-ui-message-stream": "v1",  # Required by AI SDK
        },
    )
```

### CORS Configuration

```python
# strike/api/app.py
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",             # Next.js dev
        "http://localhost:5173",             # Vite/Electron dev
        "https://api.accoladehq.dev",        # Production backend
        "https://strike.yourdomain.com",     # Production web app (TBD subdomain)
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

---

## 8. AI SDK Integration & Streaming Protocol

### AI SDK Data Stream Protocol (SSE Format)

The Python backend must format SSE responses exactly as the AI SDK expects. The key header is:

```
x-vercel-ai-ui-message-stream: v1
```

### SSE Event Format

Each SSE event is a JSON object sent as `data:` field:

```
data: {"type":"start","messageId":"msg_abc123"}

data: {"type":"text-start","id":"text_1"}

data: {"type":"text-delta","id":"text_1","delta":"Hello, "}

data: {"type":"text-delta","id":"text_1","delta":"I found "}

data: {"type":"text-delta","id":"text_1","delta":"the information you need."}

data: {"type":"text-end","id":"text_1"}

data: {"type":"finish"}

data: [DONE]
```

### Custom Data Parts for Strike-Specific Features

The AI SDK supports custom `data-*` types. Strike uses these for sub-agent visibility:

```
data: {"type":"data-agent-status","data":{"agentId":"agent_1","name":"code-explorer","status":"thinking","progress":"Searching codebase..."}}

data: {"type":"data-agent-status","data":{"agentId":"agent_1","name":"code-explorer","status":"tool-calling","currentTool":"grep_codebase"}}

data: {"type":"data-file-diff","data":{"path":"src/auth/handler.ts","status":"modified","hunks":[{"oldStart":10,"newStart":10,"old":"old code","new":"new code"}]}}

data: {"type":"data-agent-status","data":{"agentId":"agent_1","name":"code-explorer","status":"done"}}
```

### Frontend Handling

```typescript
// @strike/shared/hooks/use-strike-chat.ts
import { useChat } from '@ai-sdk/react';
import { DefaultChatTransport } from 'ai';

export function useStrikeChat(conversationId?: string) {
  const { token } = useAuth();
  const updateAgentStatus = useAgentStore((s) => s.updateAgentStatus);
  const addFileDiff = useAgentStore((s) => s.addFileDiff);

  return useChat({
    transport: new DefaultChatTransport({
      api: `${API_BASE_URL}/api/v1/chat`,
      headers: () => ({
        Authorization: `Bearer ${token}`,
      }),
      body: () => ({
        conversationId,
      }),
    }),
    onData: (data) => {
      // Handle custom data parts
      if (data.type === 'data-agent-status') {
        updateAgentStatus(data.data);
      } else if (data.type === 'data-file-diff') {
        addFileDiff(data.data);
      }
    },
  });
}
```

### Python SSE Formatter

```python
# strike/api/streaming/ai_sdk_protocol.py
import json
import uuid

class AISDKStreamFormatter:
    def __init__(self):
        self.message_id = f"msg_{uuid.uuid4().hex[:12]}"
        self.text_id = None

    def start(self) -> str:
        return f'data: {json.dumps({"type": "start", "messageId": self.message_id})}\n\n'

    def text_start(self) -> str:
        self.text_id = f"text_{uuid.uuid4().hex[:12]}"
        return f'data: {json.dumps({"type": "text-start", "id": self.text_id})}\n\n'

    def text_delta(self, text: str) -> str:
        return f'data: {json.dumps({"type": "text-delta", "id": self.text_id, "delta": text})}\n\n'

    def text_end(self) -> str:
        return f'data: {json.dumps({"type": "text-end", "id": self.text_id})}\n\n'

    def agent_status(self, agent_data: dict) -> str:
        return f'data: {json.dumps({"type": "data-agent-status", "data": agent_data})}\n\n'

    def file_diff(self, diff_data: dict) -> str:
        return f'data: {json.dumps({"type": "data-file-diff", "data": diff_data})}\n\n'

    def tool_start(self, tool_call_id: str, tool_name: str) -> str:
        return f'data: {json.dumps({"type": "tool-input-start", "toolCallId": tool_call_id, "toolName": tool_name})}\n\n'

    def tool_output(self, tool_call_id: str, output: dict) -> str:
        return f'data: {json.dumps({"type": "tool-output-available", "toolCallId": tool_call_id, "output": output})}\n\n'

    def finish(self) -> str:
        return f'data: {json.dumps({"type": "finish"})}\n\ndata: [DONE]\n\n'
```

---

## 9. Authentication (JumpCloud OIDC)

### Flow

```
┌─────────┐     ┌──────────┐     ┌───────────┐     ┌──────────────┐
│  User    │────>│ Web/App  │────>│ JumpCloud │────>│ Callback URL │
│          │     │ Login    │     │ OIDC      │     │ (with code)  │
└─────────┘     └──────────┘     └───────────┘     └──────┬───────┘
                                                          │
                                                          v
                                                   ┌──────────────┐
                                                   │ Exchange code │
                                                   │ for JWT token │
                                                   └──────┬───────┘
                                                          │
                                                          v
                                                   ┌──────────────┐
                                                   │ Store token   │
                                                   │ (web: cookie) │
                                                   │ (desktop:     │
                                                   │  safeStorage) │
                                                   └──────────────┘
```

### Web App Auth (NextAuth.js v5)

```typescript
// packages/web/app/api/auth/[...nextauth]/route.ts
import NextAuth from 'next-auth';

export const { handlers, auth, signIn, signOut } = NextAuth({
  providers: [
    {
      id: 'jumpcloud',
      name: 'JumpCloud',
      type: 'oidc',
      issuer: process.env.JUMPCLOUD_ISSUER_URL,
      clientId: process.env.JUMPCLOUD_CLIENT_ID,
      clientSecret: process.env.JUMPCLOUD_CLIENT_SECRET,
    },
  ],
  callbacks: {
    async jwt({ token, account }) {
      if (account) {
        token.accessToken = account.access_token;
      }
      return token;
    },
    async session({ session, token }) {
      session.accessToken = token.accessToken;
      return session;
    },
  },
});
```

### Desktop App Auth

For Electron, we use a custom OIDC flow:

1. Open JumpCloud login in a `BrowserWindow`
2. Intercept the callback URL
3. Exchange the authorization code for tokens
4. Store the refresh token in Electron's `safeStorage` (encrypted, OS keychain)

```typescript
// packages/desktop/electron/auth.ts
import { BrowserWindow, safeStorage } from 'electron';

export async function loginWithJumpCloud(): Promise<string> {
  const authWindow = new BrowserWindow({ width: 500, height: 700 });

  const authUrl = `${JUMPCLOUD_ISSUER}/authorize?` +
    `client_id=${CLIENT_ID}&` +
    `redirect_uri=strike-desktop://callback&` +
    `response_type=code&` +
    `scope=openid profile email`;

  authWindow.loadURL(authUrl);

  return new Promise((resolve, reject) => {
    authWindow.webContents.on('will-redirect', async (event, url) => {
      if (url.startsWith('strike-desktop://callback')) {
        event.preventDefault();
        const code = new URL(url).searchParams.get('code');
        const tokens = await exchangeCodeForTokens(code);

        // Encrypt and store refresh token
        const encrypted = safeStorage.encryptString(tokens.refresh_token);
        store.set('refreshToken', encrypted.toString('base64'));

        authWindow.close();
        resolve(tokens.access_token);
      }
    });
  });
}
```

### Backend JWT Verification

```python
# strike/api/middleware/auth.py
from fastapi import Request, HTTPException
from jose import jwt, jwk
import httpx

JUMPCLOUD_JWKS_URL = f"{JUMPCLOUD_ISSUER}/.well-known/jwks.json"

async def verify_jwt(request: Request):
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing token")

    token = auth_header.split(" ")[1]

    # Fetch JWKS and verify
    async with httpx.AsyncClient() as client:
        jwks = (await client.get(JUMPCLOUD_JWKS_URL)).json()

    payload = jwt.decode(
        token,
        jwks,
        algorithms=["RS256"],
        audience=JUMPCLOUD_CLIENT_ID,
        issuer=JUMPCLOUD_ISSUER,
    )
    return payload
```

---

## 10. Real-time Streaming & Sub-agent Visibility

### What the User Sees

When a user asks Strike to implement a feature, the UI shows:

```
┌────────────────────────────────────────────────────────────┐
│  Chat                                          Agent Panel │
│  ┌───────────────────────────────┐  ┌────────────────────┐ │
│  │ User: Implement the new auth  │  │ Agents             │ │
│  │ module for the API            │  │                    │ │
│  │                               │  │ * code-explorer    │ │
│  │ Strike: I'll implement the    │  │   Status: done     │ │
│  │ auth module. Let me start by  │  │   Found 3 files    │ │
│  │ exploring the codebase...     │  │                    │ │
│  │                               │  │ ~ coding-agent     │ │
│  │ [Streaming response here]     │  │   Status: writing  │ │
│  │                               │  │   File: auth.ts    │ │
│  │                               │  │                    │ │
│  │                               │  │ o test-writer      │ │
│  │                               │  │   Status: queued   │ │
│  │                               │  ├────────────────────┤ │
│  │                               │  │ File Changes       │ │
│  │                               │  │                    │ │
│  │                               │  │ > src/auth.ts (+)  │ │
│  │                               │  │ > src/routes.ts(~) │ │
│  │                               │  │   [View Diff]      │ │
│  └───────────────────────────────┘  └────────────────────┘ │
│  ┌───────────────────────────────────────────────────────┐ │
│  │ Ask Strike...                                  Send   │ │
│  └───────────────────────────────────────────────────────┘ │
└────────────────────────────────────────────────────────────┘
```

### Implementation

1. **Text streaming:** Handled by AI SDK `useChat` hook natively via SSE.
2. **Agent status:** Sent as custom `data-agent-status` parts in the same SSE stream.
3. **File diffs:** Sent as custom `data-file-diff` parts. Displayed using Monaco diff editor.
4. **Desktop notifications:** When agents complete, Electron main process sends OS notification via IPC.

### Monaco Diff Viewer Component

```typescript
// @strike/shared/components/chat/DiffViewer.tsx
import { DiffEditor } from '@monaco-editor/react';

interface DiffViewerProps {
  original: string;
  modified: string;
  language: string;
  fileName: string;
}

export function DiffViewer({ original, modified, language, fileName }: DiffViewerProps) {
  return (
    <div className="rounded-lg border overflow-hidden">
      <div className="bg-muted px-3 py-1 text-sm font-mono">{fileName}</div>
      <DiffEditor
        original={original}
        modified={modified}
        language={language}
        height="300px"
        theme="vs-dark"
        options={{
          readOnly: true,
          renderSideBySide: true,
          minimap: { enabled: false },
        }}
      />
    </div>
  );
}
```

---

## 11. Database & Persistence

### Overview

Strike migrates from local SQLite (used for Slack session data) to **PostgreSQL** via **Databricks Lakebase** for all persistent data. This enables multi-client access (web, desktop, Slack), proper user management, and conversation history across platforms.

### Technology Stack

| Component | Choice | Notes |
|-----------|--------|-------|
| Database | PostgreSQL (Databricks Lakebase) | User provisions the instance |
| ORM | SQLAlchemy 2.0 (async) | `sqlalchemy[asyncio]` |
| Driver | asyncpg | Native async PostgreSQL driver |
| Migrations | Alembic | Version-controlled schema changes |
| IDs | Snowflake IDs (64-bit integers) | `python-snowflake` library, NOT UUID v7 |

### Module Structure

```
strike/db/
├── __init__.py
├── engine.py          # Async engine + session factory
├── models/
│   ├── __init__.py
│   ├── base.py        # Declarative base, Snowflake ID mixin
│   ├── user.py        # User model
│   └── conversation.py # Conversation model
├── repositories/
│   ├── __init__.py
│   ├── user_repo.py
│   └── conversation_repo.py
└── migrations/        # Alembic directory
    ├── env.py
    ├── alembic.ini
    └── versions/
```

### Schema Design

#### Base & Snowflake ID Mixin

```python
# strike/db/models/base.py
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import BigInteger, DateTime, func
from snowflake import SnowflakeGenerator
from datetime import datetime

gen = SnowflakeGenerator(instance=1)  # Instance ID from config/env

class Base(DeclarativeBase):
    pass

class SnowflakeIDMixin:
    """Mixin that provides a Snowflake ID primary key."""
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=lambda: next(gen))

class TimestampMixin:
    """Mixin for created_at / updated_at."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
```

#### Users Table

```python
# strike/db/models/user.py
from sqlalchemy import String, BigInteger
from sqlalchemy.orm import Mapped, mapped_column, relationship
from strike.db.models.base import Base, SnowflakeIDMixin, TimestampMixin

class User(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    display_name: Mapped[str | None] = mapped_column(String(255))
    slack_user_id: Mapped[str | None] = mapped_column(String(50), unique=True, index=True)
    jumpcloud_sub: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)

    # Relationships
    conversations = relationship("Conversation", back_populates="user")
```

**Email matching strategy:** JumpCloud OIDC provides `email` claim. Slack API provides `users.info.email`. When a user first authenticates via web/desktop (JumpCloud), we create/find the user by email. When a Slack event comes in, we match by `slack_user_id` or fall back to email lookup. This unifies identity across platforms.

#### Conversations Table

```python
# strike/db/models/conversation.py
from sqlalchemy import String, BigInteger, ForeignKey, Enum, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from strike.db.models.base import Base, SnowflakeIDMixin, TimestampMixin
import enum

class ConversationSource(str, enum.Enum):
    SLACK = "slack"
    WEB = "web"
    DESKTOP = "desktop"

class ConversationStatus(str, enum.Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"

class Conversation(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "conversations"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(500))
    source: Mapped[ConversationSource] = mapped_column(Enum(ConversationSource), nullable=False)
    status: Mapped[ConversationStatus] = mapped_column(Enum(ConversationStatus), default=ConversationStatus.ACTIVE)

    # Slack mapping (nullable — only set for Slack-originated conversations)
    slack_channel_id: Mapped[str | None] = mapped_column(String(50), index=True)
    slack_thread_ts: Mapped[str | None] = mapped_column(String(50))

    # Claude subprocess session data — opaque JSONB blob for resume
    # This is the Claude Agent SDK session file content, persisted for subprocess resumption
    session_data: Mapped[dict | None] = mapped_column(JSONB)

    # Relationships
    user = relationship("User", back_populates="conversations")

    # Composite index for Slack lookup
    __table_args__ = (
        # Unique constraint on slack channel+thread (when both are present)
        # This prevents duplicate conversations for the same Slack thread
    )
```

#### Messages Table

Based on research into [OpenCode's 3-table model](https://github.com/sst/opencode) (session → message → parts in SQLite/Drizzle) and [Claude Code's JSONL event log](https://docs.anthropic.com/en/docs/claude-code) (`~/.claude/projects/`), Strike uses a **3-table model**: `conversations` → `messages` → `parts`.

**Design rationale:**
- **OpenCode** separates content into individual `part` rows (text, reasoning, tool, file, etc.) linked to messages. This enables streaming updates to individual parts, efficient queries by part type, and clean tool state machines.
- **Claude Code** stores one JSONL line per content block, with tool results as separate events linked by `parentUuid`. Its `toolUseResult` envelope contains rich structured data (diffs, stdout, file content).
- **Strike** adopts OpenCode's relational structure (better for PostgreSQL + UI queries) with Claude Code's rich tool metadata (structured diffs, bash output).

**Two parallel storage paths exist:**
1. `session_data` JSONB on conversations → opaque blob for Claude subprocess resumption (Claude SDK's own format)
2. `messages` + `parts` tables → structured storage for UI rendering (our schema)

Both are written during streaming. They serve different purposes and some data overlaps.

```python
# strike/db/models/message.py
from sqlalchemy import String, BigInteger, Integer, ForeignKey, Enum, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from strike.db.models.base import Base, SnowflakeIDMixin, TimestampMixin
import enum

class MessageRole(str, enum.Enum):
    USER = "user"
    ASSISTANT = "assistant"

class Message(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "messages"

    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)  # Ordering within conversation (1, 2, 3, ...)
    role: Mapped[MessageRole] = mapped_column(Enum(MessageRole), nullable=False)

    # Metadata (varies by role, stored as JSONB for flexibility)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSONB)
    # For role=assistant: {model, provider, agent, cost, tokens: {input, output, reasoning, cache_read, cache_write}, finish_reason, error}
    # For role=user: {source: "web"|"desktop"|"slack", attachments: [{filename, mime, size}]}

    # Relationships
    conversation = relationship("Conversation", back_populates="messages")
    parts = relationship("Part", back_populates="message", cascade="all, delete-orphan", order_by="Part.sequence")

    __table_args__ = (
        # Composite index for efficient conversation history queries
        # "Get all messages for conversation X, ordered by sequence"
        Index("ix_messages_conversation_sequence", "conversation_id", "sequence"),
    )
```

#### Parts Table

Each message contains one or more **parts** — individual content blocks that make up the message. This is the core of the fine-grained storage system.

```python
# strike/db/models/part.py
from sqlalchemy import String, BigInteger, Integer, ForeignKey, Enum, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from strike.db.models.base import Base, SnowflakeIDMixin, TimestampMixin
import enum

class PartType(str, enum.Enum):
    TEXT = "text"                    # Text content (user input or assistant response)
    REASONING = "reasoning"          # Agent thinking/chain-of-thought
    TOOL = "tool"                    # Tool call (state machine: pending -> running -> completed -> error)
    FILE = "file"                    # File attachment (images, documents)
    AGENT_STATUS = "agent_status"    # Sub-agent delegation and status changes
    FILE_DIFF = "file_diff"          # File modification diff (from coding agent)
    STEP_START = "step_start"        # Marks the beginning of an API call / processing step
    STEP_FINISH = "step_finish"      # Marks the end of a step with token/cost accounting
    SNAPSHOT = "snapshot"            # Git snapshot reference (worktree state)
    SUBTASK = "subtask"              # Sub-agent task delegation
    ERROR = "error"                  # Error event (API error, auth error, etc.)

class Part(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "parts"

    message_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)  # Ordering within message (0, 1, 2, ...)
    type: Mapped[PartType] = mapped_column(Enum(PartType), nullable=False)

    # The actual content — structure varies by type (see Part Data Shapes below)
    data: Mapped[dict] = mapped_column(JSONB, nullable=False)

    # Relationships
    message = relationship("Message", back_populates="parts")

    __table_args__ = (
        # Primary query: "Get all parts for a message, ordered"
        Index("ix_parts_message_sequence", "message_id", "sequence"),
        # Query: "Get all parts of a type in a conversation" (e.g., all tool calls)
        Index("ix_parts_conversation_type", "conversation_id", "type"),
    )
```

#### Part Data Shapes (JSONB `data` column)

Each part type has a specific JSONB structure. These are validated by Pydantic models in the Python layer before writing to DB.

```python
# strike/api/schemas/parts.py — Pydantic models for part data validation
from pydantic import BaseModel
from typing import Optional
from enum import Enum

# -- TEXT ------------------------------------------------------------------
class TextPartData(BaseModel):
    """data for type='text'"""
    text: str
    synthetic: bool = False              # True if generated (e.g., summary), not direct LLM output

# Example: {"text": "I found the auth module at src/auth/handler.ts", "synthetic": false}

# -- REASONING -------------------------------------------------------------
class ReasoningPartData(BaseModel):
    """data for type='reasoning'"""
    text: str
    time_start: Optional[float] = None   # Epoch ms when thinking started
    time_end: Optional[float] = None     # Epoch ms when thinking ended

# Example: {"text": "Let me analyze the codebase structure...", "time_start": 1710000000000, "time_end": 1710000002000}

# -- TOOL ------------------------------------------------------------------
class ToolStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    ERROR = "error"

class ToolPartData(BaseModel):
    """data for type='tool' — state machine tracks tool lifecycle"""
    call_id: str                         # Claude's tool_use_id (e.g., "toolu_01KoLh...")
    tool_name: str                       # e.g., "read_file", "bash", "grep_codebase"
    status: ToolStatus
    input: dict                          # Tool input parameters
    output: Optional[str] = None         # Tool output (set on completion)
    error: Optional[str] = None          # Error message (set on error)
    title: Optional[str] = None          # Human-readable summary (e.g., "Read src/auth.ts")
    time_start: Optional[float] = None
    time_end: Optional[float] = None
    # Rich metadata — varies by tool (like Claude Code's toolUseResult)
    tool_metadata: Optional[dict] = None
    # For bash: {stdout, stderr, exit_code, interrupted}
    # For read: {file_path, line_count}
    # For edit: {file_path, old_string_preview, new_string_preview, structured_patch}
    # For write: {file_path, created}

# Example (completed):
# {
#   "call_id": "toolu_01KoLh6d72u",
#   "tool_name": "bash",
#   "status": "completed",
#   "input": {"command": "git log --oneline -5", "description": "List recent commits"},
#   "output": "a1b2c3d Fix auth\ne4f5g6h Add tests\n...",
#   "title": "List recent commits",
#   "time_start": 1710000003000,
#   "time_end": 1710000004500,
#   "tool_metadata": {"stdout": "a1b2c3d Fix auth\n...", "stderr": "", "exit_code": 0, "interrupted": false}
# }

# -- FILE ------------------------------------------------------------------
class FilePartData(BaseModel):
    """data for type='file' — file attachment"""
    filename: Optional[str] = None
    mime: str                            # MIME type
    url: str                             # Data URL (data:...) or file path
    size: Optional[int] = None           # File size in bytes

# -- AGENT_STATUS ----------------------------------------------------------
class AgentStatusState(str, Enum):
    STARTED = "started"
    THINKING = "thinking"
    TOOL_CALLING = "tool_calling"
    DONE = "done"
    ERROR = "error"

class AgentStatusPartData(BaseModel):
    """data for type='agent_status' — sub-agent lifecycle"""
    agent_id: str                        # Unique agent instance ID
    agent_name: str                      # e.g., "code-explorer", "coding-agent", "slack-investigator"
    status: AgentStatusState
    progress: Optional[str] = None       # Human-readable progress text
    current_tool: Optional[str] = None   # Tool being called (when status=tool_calling)

# Example: {"agent_id": "agent_1", "agent_name": "code-explorer", "status": "thinking", "progress": "Searching codebase..."}

# -- FILE_DIFF -------------------------------------------------------------
class DiffHunk(BaseModel):
    old_start: int
    old_lines: int
    new_start: int
    new_lines: int
    lines: list[str]                     # Unified diff lines ("+added", "-removed", " context")

class FileDiffPartData(BaseModel):
    """data for type='file_diff' — file modification"""
    path: str                            # File path relative to repo root
    status: str                          # "created" | "modified" | "deleted"
    language: Optional[str] = None       # Language for syntax highlighting
    hunks: list[dict]                    # List of DiffHunk dicts
    additions: int = 0
    deletions: int = 0

# -- STEP_START ------------------------------------------------------------
class StepStartPartData(BaseModel):
    """data for type='step_start' — marks beginning of an LLM API call"""
    snapshot: Optional[str] = None       # Git tree hash at step start

# -- STEP_FINISH -----------------------------------------------------------
class StepFinishPartData(BaseModel):
    """data for type='step_finish' — marks end of step with accounting"""
    reason: str                          # "end_turn", "tool_use", "max_tokens", etc.
    cost: float                          # USD cost for this step
    tokens_input: int
    tokens_output: int
    tokens_reasoning: int = 0
    tokens_cache_read: int = 0
    tokens_cache_write: int = 0
    snapshot: Optional[str] = None       # Git tree hash at step end

# -- SNAPSHOT --------------------------------------------------------------
class SnapshotPartData(BaseModel):
    """data for type='snapshot' — git state reference"""
    snapshot: str                         # Git tree hash or commit ref
    files: list[str] = []                # List of files in snapshot

# -- SUBTASK ---------------------------------------------------------------
class SubtaskPartData(BaseModel):
    """data for type='subtask' — delegation to sub-agent"""
    prompt: str                          # Task prompt given to sub-agent
    description: str                     # Short description
    agent: str                           # Target agent name
    model: Optional[str] = None          # Model override for sub-agent

# -- ERROR -----------------------------------------------------------------
class ErrorPartData(BaseModel):
    """data for type='error' — error event"""
    error_type: str                      # "api_error", "auth_error", "timeout", "context_overflow", etc.
    message: str                         # Human-readable error message
    details: Optional[dict] = None       # Additional error context
    retryable: bool = False
```

#### Updated Module Structure

```
strike/db/
├── __init__.py
├── engine.py              # Async engine + session factory
├── models/
│   ├── __init__.py
│   ├── base.py            # Declarative base, Snowflake ID mixin, Timestamp mixin
│   ├── user.py            # User model
│   ├── conversation.py    # Conversation model
│   ├── message.py         # Message model
│   └── part.py            # Part model
├── repositories/
│   ├── __init__.py
│   ├── user_repo.py
│   ├── conversation_repo.py
│   └── message_repo.py    # Messages + Parts queries (hydration, pagination)
└── migrations/
    ├── env.py
    ├── alembic.ini
    └── versions/
```

#### Conversation History Reconstruction

To load a conversation for UI rendering:

```python
# strike/db/repositories/message_repo.py
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from strike.db.models.message import Message
from strike.db.models.part import Part

async def get_conversation_history(
    session: AsyncSession,
    conversation_id: int,
    limit: int = 50,
    before_sequence: int | None = None,
) -> list[dict]:
    """Load messages with their parts for UI rendering.

    Returns messages in chronological order, each with nested parts.
    Supports cursor-based pagination via before_sequence.
    """
    query = (
        select(Message)
        .options(selectinload(Message.parts))  # Eager load parts
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.sequence.asc())
        .limit(limit)
    )
    if before_sequence is not None:
        query = query.where(Message.sequence < before_sequence)

    result = await session.execute(query)
    messages = result.scalars().all()

    return [
        {
            "id": str(msg.id),
            "role": msg.role.value,
            "sequence": msg.sequence,
            "metadata": msg.metadata_,
            "parts": [
                {
                    "id": str(part.id),
                    "type": part.type.value,
                    "sequence": part.sequence,
                    "data": part.data,
                }
                for part in sorted(msg.parts, key=lambda p: p.sequence)
            ],
            "createdAt": msg.created_at.isoformat(),
        }
        for msg in messages
    ]
```

### Async Engine Setup

```python
# strike/db/engine.py
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from strike.common.config import settings

engine = create_async_engine(
    settings.database_url,  # e.g., "postgresql+asyncpg://user:pass@host:5432/strike"
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,      # Verify connections before use
    pool_recycle=3600,        # Recycle connections after 1 hour
)

AsyncSessionFactory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

async def get_session() -> AsyncSession:
    """FastAPI dependency for DB sessions."""
    async with AsyncSessionFactory() as session:
        yield session
```

### Migration from SQLite

The existing Slack bot stores session data on local disk (SQLite via Claude Agent SDK). Migration strategy:

1. **Phase 1 (Coexistence):** New web/desktop conversations go to PostgreSQL. Slack sessions continue using local disk.
2. **Phase 2 (Migration):** Write a one-time migration script that reads existing SQLite session files and creates corresponding `conversations` rows in PostgreSQL with `session_data` populated from the file content and `source=slack`.
3. **Phase 3 (Cutover):** Update Slack handler to use PostgreSQL for session storage. Remove local disk dependency.

> **Note:** Session data on disk is purged after 30 days, so the migration window is limited. Any sessions older than 30 days are already gone.

### Configuration

```python
# Added to strike/common/config.py (Settings class)
database_url: str = "postgresql+asyncpg://strike:password@localhost:5432/strike"
database_pool_size: int = 10
database_max_overflow: int = 20
snowflake_instance_id: int = 1  # Unique per ECS task for Snowflake ID generation
```

---

## 12. Session Management & Subprocess Pool

### Overview

Strike uses the **Claude Agent SDK subprocess model** — each active conversation gets a Claude CLI subprocess. The subprocess pool manager controls lifecycle, resource usage, and session data persistence.

### SubprocessPoolManager Design

```python
# strike/agents/pool.py
import asyncio
import time
from dataclasses import dataclass, field
from typing import Dict, Optional

@dataclass
class PooledSession:
    """A subprocess session managed by the pool."""
    conversation_id: int              # Snowflake ID
    process: asyncio.subprocess.Process
    last_active: float = field(default_factory=time.time)
    is_busy: bool = False

class SubprocessPoolManager:
    """Manages a pool of Claude Agent SDK subprocesses."""

    def __init__(
        self,
        max_pool_size: int = 20,
        idle_timeout: int = 600,        # 10 minutes
        health_check_interval: int = 60,
    ):
        self.max_pool_size = max_pool_size
        self.idle_timeout = idle_timeout
        self.health_check_interval = health_check_interval
        self._sessions: Dict[int, PooledSession] = {}
        self._lock = asyncio.Lock()
        self._eviction_task: Optional[asyncio.Task] = None

    async def start(self):
        """Start the background eviction loop."""
        self._eviction_task = asyncio.create_task(self._eviction_loop())

    async def stop(self):
        """Stop the pool and terminate all subprocesses."""
        if self._eviction_task:
            self._eviction_task.cancel()
        for session in self._sessions.values():
            await self._terminate_session(session)
        self._sessions.clear()

    async def acquire_session(self, conversation_id: int) -> PooledSession:
        """Get or create a subprocess session for a conversation.

        Flow:
        1. If session exists in pool and is idle -> mark busy, return
        2. If session doesn't exist and pool has room -> create new, return
        3. If pool is full -> evict LRU idle session, create new, return
        4. If pool is full and all busy -> wait (with timeout)
        """
        async with self._lock:
            # 1. Check for existing session
            if conversation_id in self._sessions:
                session = self._sessions[conversation_id]
                if not session.is_busy:
                    session.is_busy = True
                    session.last_active = time.time()
                    return session
                # Session exists but is busy (concurrent request to same conversation)
                raise SessionBusyError(f"Conversation {conversation_id} is already being processed")

            # 2. Pool has room — create new
            if len(self._sessions) < self.max_pool_size:
                return await self._create_session(conversation_id)

            # 3. Pool full — evict LRU idle session
            evicted = self._find_lru_idle()
            if evicted:
                await self._evict_session(evicted)
                return await self._create_session(conversation_id)

            # 4. All busy — pool exhausted
            raise PoolExhaustedError(f"Pool full ({self.max_pool_size} sessions), all busy")

    async def release_session(self, conversation_id: int):
        """Mark a session as idle after request completes."""
        async with self._lock:
            if conversation_id in self._sessions:
                session = self._sessions[conversation_id]
                session.is_busy = False
                session.last_active = time.time()

    async def _create_session(self, conversation_id: int) -> PooledSession:
        """Create a new Claude subprocess for a conversation.

        Session data flow:
        1. Load session_data JSONB from PostgreSQL conversations table
        2. Write to a temp file on disk
        3. Pass temp file path to Claude CLI subprocess (--resume flag)
        4. Subprocess reads the session file and resumes
        """
        # Load session data from DB
        session_data = await self._load_session_data(conversation_id)

        # Write to temp file if resuming
        temp_file = None
        if session_data:
            temp_file = await self._write_temp_session_file(conversation_id, session_data)

        # Start Claude subprocess
        process = await self._start_subprocess(conversation_id, resume_file=temp_file)

        session = PooledSession(
            conversation_id=conversation_id,
            process=process,
            is_busy=True,
        )
        self._sessions[conversation_id] = session
        return session

    async def _eviction_loop(self):
        """Background task: periodically evict idle sessions."""
        while True:
            await asyncio.sleep(self.health_check_interval)
            await self._evict_idle_sessions()

    async def _evict_idle_sessions(self):
        """Evict all sessions that have been idle longer than idle_timeout."""
        async with self._lock:
            now = time.time()
            to_evict = [
                s for s in self._sessions.values()
                if not s.is_busy and (now - s.last_active) > self.idle_timeout
            ]
            for session in to_evict:
                await self._evict_session(session)

    async def _evict_session(self, session: PooledSession):
        """Persist session data back to DB, then terminate subprocess."""
        # 1. Read updated session data from subprocess (if still running)
        session_data = await self._read_session_data_from_subprocess(session)

        # 2. Persist to PostgreSQL
        if session_data:
            await self._persist_session_data(session.conversation_id, session_data)

        # 3. Terminate subprocess
        await self._terminate_session(session)

        # 4. Remove from pool
        del self._sessions[session.conversation_id]

    def _find_lru_idle(self) -> Optional[PooledSession]:
        """Find the least-recently-used idle session."""
        idle = [s for s in self._sessions.values() if not s.is_busy]
        if not idle:
            return None
        return min(idle, key=lambda s: s.last_active)

    def get_pool_stats(self) -> dict:
        """Return pool statistics for monitoring."""
        return {
            "total": len(self._sessions),
            "busy": sum(1 for s in self._sessions.values() if s.is_busy),
            "idle": sum(1 for s in self._sessions.values() if not s.is_busy),
            "max_size": self.max_pool_size,
        }
```

### Session Data Persistence Flow

```
┌─────────────┐    1. Load session_data    ┌──────────────┐
│  PostgreSQL  │ ◄─────────────────────────│  Pool Manager │
│  (JSONB col) │                           │               │
└──────┬───────┘                           └───────┬───────┘
       │                                           │
       │  2. Write to temp file                    │
       │                                           ▼
       │                                   ┌───────────────┐
       │                                   │  Temp File     │
       │                                   │  /tmp/strike/  │
       │                                   │  {conv_id}.json│
       │                                   └───────┬───────┘
       │                                           │
       │                                   3. --resume flag │
       │                                           ▼
       │                                   ┌───────────────┐
       │                                   │  Claude CLI    │
       │  5. Persist back on               │  Subprocess    │
       │     eviction/checkpoint           │               │
       │ ◄─────────────────────────────────│  4. Updates    │
       │                                   │  session file  │
       │                                   └───────────────┘
```

**Key points:**
- Session data is **never lost** — it's always in PostgreSQL. The temp file is transient.
- On subprocess eviction, updated session data is read back and persisted to DB.
- On crash, the last-persisted session data in DB is used for resume (may lose the last few interactions).
- Temp files are cleaned up on eviction and on process startup.

### Configuration

```python
# Added to strike/common/config.py (Settings class)
subprocess_pool_max_size: int = 20
subprocess_pool_idle_timeout: int = 600       # 10 minutes in seconds
subprocess_pool_health_check_interval: int = 60
subprocess_temp_dir: str = "/tmp/strike/sessions"
```

### Integration with Existing Code

The pool manager replaces the direct subprocess creation in `strike/agents/session.py`. The existing `create_session` function will be refactored to go through the pool:

```python
# Before (current): direct subprocess creation per Slack thread
session = await create_session(thread_ts=thread_ts, ...)

# After: pool-managed sessions
pool = get_pool_manager()  # Singleton
pooled = await pool.acquire_session(conversation_id)
try:
    result = await process_message(pooled.process, message)
finally:
    await pool.release_session(conversation_id)
```

### Dual-Write During Streaming

When processing a user message, the Python handler performs a **dual-write** — simultaneously streaming SSE to the client and persisting messages/parts to PostgreSQL:

```
Claude subprocess ─── stdout events ───> Python handler
                                              │
                                    ┌─────────┴──────────┐
                                    │                    │
                                    ▼                    ▼
                            SSE to client         PostgreSQL
                         (AI SDK format)     (messages + parts)
```

```python
# strike/api/routes/chat.py (expanded from §7)

@router.post("/chat")
async def chat(request: Request, db: AsyncSession = Depends(get_session)):
    body = await request.json()
    conversation_id = body.get("conversationId")

    pool = get_pool_manager()
    pooled = await pool.acquire_session(conversation_id)
    formatter = AISDKStreamFormatter()
    persister = MessagePersister(db, conversation_id)

    async def event_generator():
        try:
            # Create user message in DB
            user_msg = await persister.create_user_message(body["messages"][-1])

            # Create assistant message (will be populated as we stream)
            assistant_msg = await persister.create_assistant_message()

            yield formatter.start(assistant_msg.id)

            async for event in pooled.stream(body["messages"][-1]):
                # 1. Format for SSE (to client)
                sse_data = formatter.format(event)
                yield sse_data

                # 2. Persist to DB (parallel)
                await persister.handle_event(assistant_msg.id, event)

            yield formatter.finish()

            # Finalize assistant message metadata (total cost, tokens)
            await persister.finalize_message(assistant_msg.id)
        finally:
            await pool.release_session(conversation_id)

    return StreamingResponse(event_generator(), ...)
```

```python
# strike/api/streaming/persister.py

from strike.db.models.message import Message, MessageRole
from strike.db.models.part import Part, PartType

class MessagePersister:
    """Writes messages and parts to PostgreSQL during streaming.

    Sits alongside the AISDKStreamFormatter — while the formatter converts
    subprocess events to SSE for the client, this class persists them to DB
    for later reconstruction of conversation history.
    """

    def __init__(self, db: AsyncSession, conversation_id: int):
        self.db = db
        self.conversation_id = conversation_id
        self._msg_sequence = 0
        self._part_sequence = 0
        self._text_part_id: int | None = None  # Track current text part for delta accumulation

    async def create_user_message(self, user_input: dict) -> Message:
        """Persist the user's message and its text part."""
        self._msg_sequence += 1
        msg = Message(
            conversation_id=self.conversation_id,
            sequence=self._msg_sequence,
            role=MessageRole.USER,
        )
        self.db.add(msg)
        await self.db.flush()  # Get the snowflake ID

        # Add text part
        self._part_sequence = 0
        content = user_input.get("content", "")
        text = content if isinstance(content, str) else content[0].get("text", "")
        part = Part(
            message_id=msg.id,
            conversation_id=self.conversation_id,
            sequence=self._part_sequence,
            type=PartType.TEXT,
            data={"text": text},
        )
        self.db.add(part)
        await self.db.flush()
        return msg

    async def create_assistant_message(self) -> Message:
        """Create the assistant message row (parts added as events stream in)."""
        self._msg_sequence += 1
        self._part_sequence = 0
        self._text_part_id = None
        msg = Message(
            conversation_id=self.conversation_id,
            sequence=self._msg_sequence,
            role=MessageRole.ASSISTANT,
        )
        self.db.add(msg)
        await self.db.flush()
        return msg

    async def handle_event(self, message_id: int, event: dict):
        """Route subprocess event to appropriate part creation/update."""
        event_type = event.get("type")

        if event_type == "text":
            await self._upsert_text_part(message_id, event["text"])

        elif event_type == "thinking":
            self._part_sequence += 1
            part = Part(
                message_id=message_id,
                conversation_id=self.conversation_id,
                sequence=self._part_sequence,
                type=PartType.REASONING,
                data={"text": event["text"], "time_start": event.get("time_start")},
            )
            self.db.add(part)

        elif event_type == "tool_use":
            self._part_sequence += 1
            part = Part(
                message_id=message_id,
                conversation_id=self.conversation_id,
                sequence=self._part_sequence,
                type=PartType.TOOL,
                data={
                    "call_id": event["id"],
                    "tool_name": event["name"],
                    "status": "running",
                    "input": event["input"],
                    "time_start": event.get("time_start"),
                },
            )
            self.db.add(part)

        elif event_type == "tool_result":
            # Update existing tool part status -> completed/error
            await self._update_tool_part(event["tool_use_id"], event)

        elif event_type == "agent_status":
            self._part_sequence += 1
            part = Part(
                message_id=message_id,
                conversation_id=self.conversation_id,
                sequence=self._part_sequence,
                type=PartType.AGENT_STATUS,
                data=event["data"],
            )
            self.db.add(part)

        elif event_type == "file_diff":
            self._part_sequence += 1
            part = Part(
                message_id=message_id,
                conversation_id=self.conversation_id,
                sequence=self._part_sequence,
                type=PartType.FILE_DIFF,
                data=event["data"],
            )
            self.db.add(part)

        await self.db.flush()

    async def _upsert_text_part(self, message_id: int, text: str):
        """Accumulate text deltas into a single text part."""
        if self._text_part_id is not None:
            # Update existing text part (append delta)
            part = await self.db.get(Part, self._text_part_id)
            if part:
                part.data = {"text": part.data["text"] + text, "synthetic": False}
        else:
            # Create new text part
            self._part_sequence += 1
            part = Part(
                message_id=message_id,
                conversation_id=self.conversation_id,
                sequence=self._part_sequence,
                type=PartType.TEXT,
                data={"text": text, "synthetic": False},
            )
            self.db.add(part)
            await self.db.flush()
            self._text_part_id = part.id

    async def _update_tool_part(self, tool_use_id: str, result: dict):
        """Update a tool part from pending/running -> completed/error."""
        # Find the tool part by call_id in JSONB data
        from sqlalchemy import select, text
        stmt = (
            select(Part)
            .where(Part.conversation_id == self.conversation_id)
            .where(Part.type == PartType.TOOL)
            .where(Part.data["call_id"].as_string() == tool_use_id)
        )
        row = await self.db.execute(stmt)
        part = row.scalar_one_or_none()
        if part:
            is_error = result.get("is_error", False)
            part.data = {
                **part.data,
                "status": "error" if is_error else "completed",
                "output": result.get("content") if not is_error else None,
                "error": result.get("content") if is_error else None,
                "time_end": result.get("time_end"),
                "tool_metadata": result.get("tool_metadata"),
            }

    async def finalize_message(self, message_id: int):
        """Set final metadata on the assistant message (cost, tokens, etc.)."""
        msg = await self.db.get(Message, message_id)
        if msg:
            # Aggregate step_finish parts for total cost/tokens
            from sqlalchemy import select, func
            stmt = (
                select(Part.data)
                .where(Part.message_id == message_id)
                .where(Part.type == PartType.STEP_FINISH)
            )
            result = await self.db.execute(stmt)
            step_finishes = [row[0] for row in result.all()]

            total_cost = sum(sf.get("cost", 0) for sf in step_finishes)
            total_input = sum(sf.get("tokens_input", 0) for sf in step_finishes)
            total_output = sum(sf.get("tokens_output", 0) for sf in step_finishes)
            total_reasoning = sum(sf.get("tokens_reasoning", 0) for sf in step_finishes)

            msg.metadata_ = {
                **(msg.metadata_ or {}),
                "cost": total_cost,
                "tokens": {
                    "input": total_input,
                    "output": total_output,
                    "reasoning": total_reasoning,
                },
            }
        await self.db.commit()
```

---

## 13. Unified Conversations (Slack <-> Web)

### Overview

All conversations across Slack, web, and desktop share a single canonical identifier: a **Snowflake ID** (64-bit integer). This enables users to view their Slack conversations in the web app and vice versa.

### Snowflake ID as Canonical Identifier

```python
from snowflake import SnowflakeGenerator

gen = SnowflakeGenerator(instance=settings.snowflake_instance_id)

# Generate a new conversation ID
conversation_id = next(gen)  # e.g., 7199254740992  (64-bit integer)
```

**Why Snowflake IDs (not UUID v7):**
- 64-bit integer — smaller, faster indexing in PostgreSQL
- Time-ordered — naturally sortable by creation time
- Unique across instances — instance ID prevents collisions in multi-service deployments
- Compact — fits in a JavaScript `number` (safe up to 2^53)

### Conversation Creation Flows

#### From Slack (New Thread)

```
User sends message in Slack thread
       │
       ▼
Slack handler receives event with (channel_id, thread_ts)
       │
       ▼
Look up conversation by (slack_channel_id, slack_thread_ts)
       │
       ├── Found → Use existing conversation.id
       │
       └── Not found → Create new conversation:
                conversation_id = next(snowflake_gen)
                INSERT INTO conversations (
                    id = conversation_id,
                    user_id = lookup_user_by_slack_id(event.user),
                    source = 'slack',
                    slack_channel_id = channel_id,
                    slack_thread_ts = thread_ts,
                )
```

#### From Web / Desktop (New Chat)

```
User clicks "New Chat" in web/desktop
       │
       ▼
Frontend calls POST /api/v1/chat with no conversationId
       │
       ▼
Backend creates new conversation:
    conversation_id = next(snowflake_gen)
    INSERT INTO conversations (
        id = conversation_id,
        user_id = authenticated_user.id,
        source = 'web' | 'desktop',
        slack_channel_id = NULL,
        slack_thread_ts = NULL,
    )
       │
       ▼
Return conversation_id in SSE stream start event
Frontend stores it for subsequent messages
```

#### Resume Existing Conversation (Any Client)

```
User opens existing conversation (by ID) from any client
       │
       ▼
Frontend calls POST /api/v1/chat with conversationId=<snowflake_id>
       │
       ▼
Backend verifies conversation belongs to authenticated user
       │
       ▼
Pool manager acquires/creates subprocess with session data from DB
       │
       ▼
Claude subprocess resumes from persisted session
```

### User Identity Mapping

```
┌──────────────────┐         email match         ┌──────────────────┐
│   JumpCloud OIDC  │ ────────────────────────── │   Slack User ID   │
│   (web/desktop)   │                            │   (Slack bot)     │
│                   │                            │                   │
│   email: alice@   │ ◄═══════════════════════► │   email: alice@   │
│   sub: jc_abc123  │         same user          │   id: U12345      │
└──────────────────┘                             └──────────────────┘
                    ↘                           ↙
                      ┌──────────────────────┐
                      │      users table      │
                      │                       │
                      │  id: 7199254740992    │
                      │  email: alice@co.com  │
                      │  slack_user_id: U12345│
                      │  jumpcloud_sub: jc_abc│
                      └──────────────────────┘
```

**Mapping logic:**
1. **First JumpCloud login:** Create user with `email` + `jumpcloud_sub`. `slack_user_id` is NULL initially.
2. **First Slack message:** Look up user by `slack_user_id`. If not found, look up by email (from Slack API `users.info`). If email matches an existing JumpCloud user → set `slack_user_id` on that row. If no match → create new user with `slack_user_id` + email.
3. **Subsequent requests:** Direct lookup by `jumpcloud_sub` (web/desktop) or `slack_user_id` (Slack).

### Cross-Platform Visibility

Once conversations are unified:
- **Web/Desktop:** `GET /api/v1/conversations` returns ALL conversations for the user, including Slack-originated ones. Slack conversations show with a Slack icon and channel name.
- **Slack:** Continues to work as before. The Slack handler just uses the DB-backed conversation instead of local disk.
- **Future:** Deep links from web to the original Slack thread (`https://accolade.slack.com/archives/{channel_id}/p{thread_ts}`).

---

## 14. Feature Breakdown

### Feature 1: Chat / Q&A (MVP)

The same Q&A capability currently available via Slack — ask questions about code, Confluence, Figma, Slack history, etc.

**Components needed:**
- `ChatContainer` — Main chat interface
- `ChatMessageList` — Scrollable message list with auto-scroll
- `ChatInput` — Input with file attachments (using AI Elements `PromptInput`)
- `Message` — Individual message (using AI Elements `Message`)
- `Sources` — Source citations (using AI Elements `Sources`)
- `ConversationList` — Sidebar with conversation history
- `Reasoning` — Chain-of-thought display (using AI Elements `Reasoning`)

**Backend endpoints needed:**
- `POST /api/v1/chat` (SSE stream)
- `GET /api/v1/conversations`
- `GET /api/v1/conversations/:id`
- `DELETE /api/v1/conversations/:id`

### Feature 2: Feature Implementation (Future)

View and manage feature implementation workflows — planning, coding, worktree management.

**Additional components:**
- `AgentStatusPanel` — Real-time sub-agent progress
- `DiffViewer` — Monaco-based file diff viewer
- `FileTree` — File tree view (using AI Elements `FileTree`)
- `Plan` — Agent plan display (using AI Elements `Plan`)
- `Task` — Task progress tracking (using AI Elements `Task`)

**Additional endpoints:**
- `GET /api/v1/agents/:conversationId/status` (SSE stream)
- `GET /api/v1/worktrees`
- `POST /api/v1/worktrees/:id/approve`

### Feature 3: Changelog (Future)

Generate and view changelogs.

### Feature 4: PR Review (Future)

Review PRs with AI assistance — this integrates into the coding feature.

---

## 15. MVP Scope & Phasing

### Phase 1: Project Skeleton (Week 1)

- [ ] Set up `strike-ui/` pnpm monorepo with workspace config
- [ ] Initialize `@strike/shared` package with TypeScript, Tailwind, shadcn/ui
- [ ] Initialize `@strike/web` Next.js app with App Router
- [ ] Initialize `@strike/desktop` Electron app with Vite
- [ ] Set up shared Tailwind config/preset
- [ ] Install AI Elements components into `@strike/shared`
- [ ] Verify shared components render in both web and desktop
- [ ] Set up ESLint, Prettier, TypeScript configs
- [ ] Dark/light theme with system preference detection

### Phase 2: Database & Authentication (Week 1-2)

- [ ] Provision PostgreSQL (Databricks Lakebase)
- [ ] Set up SQLAlchemy 2.0 async engine + session factory
- [ ] Create Alembic migration environment
- [ ] Write initial migration: `users` + `conversations` tables
- [ ] Research OpenCode message storage -> design `messages` + `parts` table schema (**DONE** — 3-table model adopted)
- [ ] Write migration for `messages` + `parts` tables
- [ ] Set up NextAuth.js with JumpCloud OIDC in web app
- [ ] Set up Electron OIDC flow with `safeStorage`
- [ ] Create `useAuth` hook in `@strike/shared`
- [ ] Create auth middleware for Python backend (`/api/v1/auth/verify`)
- [ ] Add `middleware.ts` for protected routes in Next.js
- [ ] Implement user creation/lookup by email (JumpCloud + Slack mapping)

### Phase 3: Chat / Q&A Feature (Week 2-3)

- [ ] Build `SubprocessPoolManager` with configurable pool size (20), idle timeout (10 min)
- [ ] Build session data persistence flow (DB → temp file → subprocess → DB)
- [ ] Build `POST /api/v1/chat` endpoint in Python (AI SDK Data Stream protocol)
- [ ] Build `AISDKStreamFormatter` in Python
- [ ] Build conversation CRUD endpoints (`/api/v1/conversations`)
- [ ] Implement message persistence during streaming
- [ ] Create `useStrikeChat` hook wrapping `useChat`
- [ ] Build `ChatContainer`, `ChatMessageList`, `ChatInput` components
- [ ] Build `ConversationList` sidebar component
- [ ] Build `AppShell` layout with sidebar
- [ ] Integrate source citations display
- [ ] Wire up Electron app with same components
- [ ] Test streaming in both web and desktop

### Phase 4: Agent Visibility (Week 3-4)

- [ ] Add custom `data-agent-status` parts to SSE stream
- [ ] Add custom `data-file-diff` parts to SSE stream
- [ ] Build `AgentStatusPanel` component
- [ ] Integrate Monaco diff viewer
- [ ] Add desktop notifications via Electron IPC
- [ ] Build agent status Zustand store

### Phase 5: Unified Conversations & Polish (Week 4)

- [ ] Update Slack handler to use PostgreSQL-backed conversations
- [ ] Implement Slack ↔ web conversation visibility
- [ ] Write SQLite → PostgreSQL migration script for existing Slack sessions
- [ ] Electron DMG packaging with electron-builder
- [ ] macOS code signing and notarization
- [ ] Deploy web app to Vercel
- [ ] Error handling and loading states
- [ ] Responsive design

---

## 16. Development Workflow

### Local Development

```bash
# Terminal 1: Python backend (starts Slack listener + health server + API server)
cd zeus_backend/strike
source .venv/bin/activate
python -m strike.main

# Terminal 2: Next.js web app
cd zeus_backend/strike/strike-ui
pnpm dev --filter @strike/web  # Starts Next.js on localhost:3000

# Terminal 3: Electron app
cd zeus_backend/strike/strike-ui
pnpm dev --filter @strike/desktop  # Starts Vite dev server + Electron
```

### Scripts

```json
// strike-ui/package.json
{
  "scripts": {
    "dev": "pnpm -r dev",
    "dev:web": "pnpm --filter @strike/web dev",
    "dev:desktop": "pnpm --filter @strike/desktop dev",
    "build": "pnpm -r build",
    "build:web": "pnpm --filter @strike/web build",
    "build:desktop": "pnpm --filter @strike/desktop build",
    "package:desktop": "pnpm --filter @strike/desktop package",
    "lint": "pnpm -r lint",
    "typecheck": "pnpm -r typecheck"
  }
}
```

### Environment Variables

```env
# strike-ui/.env.local (web app)
NEXTAUTH_URL=http://localhost:3000
NEXTAUTH_SECRET=your-secret
JUMPCLOUD_ISSUER_URL=https://oauth.id.jumpcloud.com/
JUMPCLOUD_CLIENT_ID=your-client-id
JUMPCLOUD_CLIENT_SECRET=your-client-secret
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000

# strike-ui/.env.desktop (electron app)
VITE_API_BASE_URL=http://localhost:8000
VITE_JUMPCLOUD_ISSUER_URL=https://oauth.id.jumpcloud.com/
VITE_JUMPCLOUD_CLIENT_ID=your-client-id
```

### Database Development

```bash
# Create a new migration
cd zeus_backend/strike
alembic -c strike/db/migrations/alembic.ini revision --autogenerate -m "description"

# Run migrations
alembic -c strike/db/migrations/alembic.ini upgrade head

# Rollback one migration
alembic -c strike/db/migrations/alembic.ini downgrade -1
```

---

## 17. Deployment

### Web App to Vercel

```json
// strike-ui/vercel.json
{
  "buildCommand": "pnpm build:web",
  "outputDirectory": "packages/web/.next",
  "installCommand": "pnpm install",
  "framework": "nextjs",
  "rootDirectory": "strike-ui"
}
```

Environment variables set in Vercel dashboard:
- `NEXTAUTH_URL`, `NEXTAUTH_SECRET`
- `JUMPCLOUD_*` credentials
- `NEXT_PUBLIC_API_BASE_URL` -> Points to Python backend URL

### Electron to DMG

```bash
# Build and package
pnpm --filter @strike/desktop build
pnpm --filter @strike/desktop package

# Output: packages/desktop/dist/Strike-x.x.x.dmg
```

### Python Backend

The new API server runs **in the same process** as the Slack Socket Mode listener initially (uvicorn as asyncio task on port 8000). No separate ECS service needed for MVP.

**Current architecture (MVP):**
```
ECS Task (single container)
├── Slack Socket Mode listener
├── aiohttp health server (:8080)
└── uvicorn API server (:8000)    ← NEW
```

**Future architecture (when scaling requires it):**
```
ECS Service 1: Slack Bot          ECS Service 2: API Server
├── Slack Socket Mode             ├── uvicorn strike.api.app:app
├── aiohttp health (:8080)        ├── Port 8000
└── SubprocessPoolManager         └── SubprocessPoolManager

                 ↕ Both connect to ↕
              PostgreSQL (Lakebase)
```

Splitting is trivial — the FastAPI app is a standalone module. Just change the Dockerfile `CMD` to `uvicorn strike.api.app:app` and deploy as a separate ECS service. No code changes needed.

---

## 18. Resolved Decisions

Summary of all architectural decisions made during the Q&A sessions:

| # | Topic | Decision | Rationale |
|---|-------|----------|-----------|
| 1 | Backend language | Python stays | Existing codebase, Claude Agent SDK is Python-based |
| 2 | Frontend framework | Next.js 15 (App Router) | SSR, file-based routing, Vercel deployment |
| 3 | Desktop framework | Electron + Vite | Cross-platform (macOS first), shared React components |
| 4 | Monorepo location | `strike-ui/` sibling to `strike/` | Clean separation from Python code |
| 5 | Package manager | pnpm workspaces | Fast, disk-efficient, good monorepo support |
| 6 | UI components | shadcn/ui + AI Elements | AI-native components, copy-paste ownership |
| 7 | AI SDK integration | `useChat` + `DefaultChatTransport` | Direct SSE to Python backend, no proxy |
| 8 | Streaming protocol | AI SDK Data Stream (SSE) | Header `x-vercel-ai-ui-message-stream: v1` |
| 9 | Auth provider | JumpCloud OIDC (already configured) | Company SSO, NextAuth.js v5 for web |
| 10 | Desktop auth storage | Electron `safeStorage` | OS keychain encryption |
| 11 | State management | Zustand | Lightweight, no boilerplate |
| 12 | Diff viewer | Monaco Editor (side-by-side) | Rich code diff experience |
| 13 | Theme | Dark/light with system preference | User expectation for dev tools |
| 14 | Database | PostgreSQL via Databricks Lakebase | User provisions, managed service |
| 15 | ORM | SQLAlchemy 2.0 (async) + Alembic | Mature, async support, migration tooling |
| 16 | Database driver | asyncpg | Native async PostgreSQL |
| 17 | ID generation | Snowflake IDs (64-bit int) | NOT UUID v7; compact, time-ordered |
| 18 | Session data storage | JSONB column in conversations table | Subprocess resume from DB, not disk |
| 19 | Message storage | Write to DB during streaming | Fine-grained UI rendering; schema TBD |
| 20 | SQLite migration | Migrate everything to PostgreSQL | Single source of truth |
| 21 | User identity mapping | Email matching (JumpCloud ↔ Slack) | Same email = same user |
| 22 | Subprocess model | Keep Claude Agent SDK subprocesses | Configurable pool manager, NOT rewrite |
| 23 | Pool size | 20 concurrent subprocesses (default) | Suitable for 20-100 users |
| 24 | Idle timeout | 10 minutes | Balance responsiveness vs resources |
| 25 | Process architecture | Uvicorn as asyncio task (same process) | Easy to split later, no overhead now |
| 26 | API versioning | `/api/v1/` from start | Future-proof, easy to evolve |
| 27 | Frontend→Backend calls | Direct CORS (no Next.js proxy) | SSE through Vercel serverless has timeout limits |
| 28 | Rate limiting | Skip for now | Low user count, add later if needed |
| 29 | Electron offline | Read-only SQLite cache (better-sqlite3) | View past conversations offline |
| 30 | Desktop notifications | Basic macOS notifications | Long-running task completion alerts |
| 31 | Window model | Single window + sidebar | Iterate to multi-window later |
| 32 | App name | "Strike" | Consistent with Slack bot name |
| 33 | MVP approach | Skeleton + Chat/Q&A first | Document everything, then iterate |
| 34 | Web deployment | Vercel (custom subdomain TBD) | Easy Next.js deployment |
| 35 | `dashboard/` directory | Separate project, ignore | Not related to Strike UI |

---

## 19. Future Work

- ~~**Messages table schema research**~~ — **DONE**: Researched OpenCode (3-table SQLite model) and Claude Code (JSONL event log). Adopted OpenCode's `messages` + `parts` architecture. See §11.
- **System tray** with quick-access chat
- **Global keyboard shortcuts** (e.g., Cmd+Shift+S to open Strike)
- **Auto-update** for the Electron app via `electron-updater`
- **Multi-window** support (detach conversations into separate windows)
- **File system access** in Electron for local repository browsing
- **Changelog feature** in the webapp
- **PR Review feature** with inline code comments
- **Feature implementation dashboard** with Kanban-style view
- **Usage analytics** and cost tracking dashboard
- **Slack deep links** — click a conversation in the webapp to view the original Slack thread
- **Rate limiting** — add when user base grows or abuse patterns emerge
- **Conversation search** — full-text search across all conversations
- **Electron auto-update** via `electron-updater` + GitHub releases or S3

---

## Appendix A: AI Elements Components to Install

```bash
# Run these in packages/shared/
pnpm dlx ai-elements@latest add message
pnpm dlx ai-elements@latest add attachments
pnpm dlx ai-elements@latest add chain-of-thought
pnpm dlx ai-elements@latest add reasoning
pnpm dlx ai-elements@latest add code-block
pnpm dlx ai-elements@latest add file-tree
pnpm dlx ai-elements@latest add sources
pnpm dlx ai-elements@latest add plan
pnpm dlx ai-elements@latest add task
pnpm dlx ai-elements@latest add prompt-input
pnpm dlx ai-elements@latest add tool
pnpm dlx ai-elements@latest add conversation
pnpm dlx ai-elements@latest add shimmer
pnpm dlx ai-elements@latest add suggestion
```

## Appendix B: Key Dependencies per Package

### `@strike/shared`

```json
{
  "dependencies": {
    "@ai-sdk/react": "^1.x",
    "ai": "^5.x",
    "zustand": "^5.x",
    "@monaco-editor/react": "^4.x",
    "clsx": "^2.x",
    "tailwind-merge": "^2.x",
    "lucide-react": "^0.x"
  },
  "peerDependencies": {
    "react": "^19.0.0",
    "react-dom": "^19.0.0"
  }
}
```

### `@strike/web`

```json
{
  "dependencies": {
    "@strike/shared": "workspace:*",
    "next": "^15.x",
    "next-auth": "^5.x",
    "react": "^19.x",
    "react-dom": "^19.x"
  }
}
```

### `@strike/desktop`

```json
{
  "dependencies": {
    "@strike/shared": "workspace:*",
    "react": "^19.x",
    "react-dom": "^19.x",
    "react-router-dom": "^7.x"
  },
  "devDependencies": {
    "electron": "^35.x",
    "electron-builder": "^25.x",
    "vite": "^6.x",
    "@vitejs/plugin-react": "^4.x",
    "better-sqlite3": "^11.x"
  }
}
```

### Python (new dependencies)

```
# In pyproject.toml [project.dependencies] or requirements.txt
python-jose[cryptography]        # JWT verification
httpx                            # Already used, for JWKS fetching
sqlalchemy[asyncio]>=2.0         # Async ORM
alembic                          # Database migrations
asyncpg                          # Async PostgreSQL driver
python-snowflake                 # Snowflake ID generation
uvicorn[standard]                # ASGI server (if not already present)
```
