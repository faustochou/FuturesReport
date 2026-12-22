<template>
  <main class="admin-page">
    <section class="admin-header">
      <div>
        <p class="eyebrow">{{ $t('admin.consoleLabel') }}</p>
        <h1>{{ $t('admin.title') }}</h1>
      </div>
      <button v-if="admin" class="logout-btn" type="button" @click="logoutAdmin">{{ $t('admin.logout') }}</button>
    </section>

    <!-- ── Login ── -->
    <section v-if="!admin" class="login-panel">
      <h2>{{ $t('admin.loginTitle') }}</h2>
      <form class="form-grid" @submit.prevent="submitAdminLogin">
        <label>
          <span>{{ $t('admin.loginUsername') }}</span>
          <input v-model.trim="loginForm.username" autocomplete="username" required />
        </label>
        <label>
          <span>{{ $t('admin.loginPassword') }}</span>
          <input v-model="loginForm.password" autocomplete="current-password" type="password" required />
        </label>
        <button class="primary-btn" type="submit" :disabled="loading">
          {{ loading ? $t('admin.loggingIn') : $t('admin.loginBtn') }}
        </button>
      </form>
      <p class="hint">{{ $t('admin.loginHint') }}</p>
      <p v-if="error" class="error-text">{{ error }}</p>
    </section>

    <!-- ── Tabs (logged-in) ── -->
    <template v-else>
      <nav class="tab-bar">
        <button
          v-for="tab in tabs"
          :key="tab.id"
          class="tab-btn"
          :class="{ active: activeTab === tab.id }"
          type="button"
          @click="activeTab = tab.id"
        >{{ $t(`admin.${tab.labelKey}`) }}</button>
      </nav>

      <!-- ── Dashboard ── -->
      <section v-if="activeTab === 'dashboard'" class="dashboard-panel">
        <div class="stat-grid">
          <div class="stat-card">
            <p class="stat-value">{{ stats.total_users ?? '—' }}</p>
            <p class="stat-label">{{ $t('admin.statTotalUsers') }}</p>
          </div>
          <div class="stat-card">
            <p class="stat-value">{{ stats.active_users ?? '—' }}</p>
            <p class="stat-label">{{ $t('admin.statActiveUsers') }}</p>
          </div>
          <div class="stat-card">
            <p class="stat-value">{{ stats.admin_users ?? '—' }}</p>
            <p class="stat-label">{{ $t('admin.statAdmins') }}</p>
          </div>
          <div class="stat-card">
            <p class="stat-value">{{ stats.llm_configured ?? '—' }}</p>
            <p class="stat-label">{{ $t('admin.statLlm') }}</p>
          </div>
          <div v-if="system.memory_percent !== undefined" class="stat-card">
            <p class="stat-value">{{ system.memory_percent }}%</p>
            <p class="stat-label">{{ $t('admin.statMemory') }}</p>
          </div>
          <div v-if="system.cpu_percent !== undefined" class="stat-card">
            <p class="stat-value">{{ system.cpu_percent }}%</p>
            <p class="stat-label">{{ $t('admin.statCpu') }}</p>
          </div>
        </div>
        <button class="icon-btn refresh-btn" type="button" @click="loadDashboard">{{ $t('admin.refresh') }}</button>
      </section>

      <!-- ── User Management ── -->
      <section v-if="activeTab === 'users'" class="admin-layout">
        <aside class="user-list">
          <div class="section-title">
            <div>
              <p class="eyebrow">{{ $t('admin.registeredUsers') }}</p>
              <h2>{{ $t('admin.userListTitle') }}</h2>
            </div>
            <button class="icon-btn" type="button" title="Refresh" @click="loadUsers">↻</button>
          </div>

          <label class="search-box">
            <span>{{ $t('admin.search') }}</span>
            <input v-model.trim="query" placeholder="username / provider / model" />
          </label>

          <div class="users-table">
            <button
              v-for="user in filteredUsers"
              :key="user.user_id"
              class="user-row"
              :class="{ active: selectedUser?.user_id === user.user_id, inactive: !user.is_active }"
              type="button"
              @click="selectUser(user)"
            >
              <span>
                <strong>{{ user.username }}</strong>
                <small>{{ user.user_id }}</small>
              </span>
              <span class="badges">
                <span class="pill admin-pill" v-if="user.is_admin">Admin</span>
                <span class="pill inactive-pill" v-if="!user.is_active">{{ $t('admin.disabled') }}</span>
                <span class="pill" :class="{ ready: user.llm_configured }">
                  {{ user.llm_configured ? 'LLM ✓' : 'LLM —' }}
                </span>
                <span
                  class="pill"
                  :class="user.subscription?.status === 'active' ? 'sub-active-pill' : 'sub-none-pill'"
                >
                  {{ user.subscription ? user.subscription.tier_code : $t('admin.noSub') }}
                </span>
              </span>
            </button>
          </div>
        </aside>

        <section class="editor-panel">
          <template v-if="selectedUser">
            <div class="section-title">
              <div>
                <p class="eyebrow">{{ $t('admin.editUser') }}</p>
                <h2>{{ $t('admin.editUserTitle', { username: selectedUser.username }) }}</h2>
              </div>
              <div class="header-badges">
                <span class="pill admin-pill" v-if="selectedUser.is_admin">Admin</span>
                <span class="pill inactive-pill" v-if="!selectedUser.is_active">{{ $t('admin.alreadyDisabled') }}</span>
                <span class="pill ready" v-if="selectedUser.own_llm_configured">
                  API Key: {{ selectedUser.llm?.api_key_hint }}
                </span>
              </div>
            </div>

            <!-- Basic info form -->
            <form class="editor-form" @submit.prevent="saveUser">
              <label>
                <span>{{ $t('admin.usernameLabel') }}</span>
                <input v-model.trim="editForm.username" required minlength="3" />
              </label>
              <label>
                <span>{{ $t('admin.resetPassword') }}</span>
                <input v-model="editForm.password" type="password" minlength="8" :placeholder="$t('admin.passwordPlaceholder')" />
              </label>
              <div class="divider"></div>
              <label>
                <span>{{ $t('admin.llmProvider') }}</span>
                <select v-model="editForm.llm.provider" @change="syncProviderDefaults">
                  <option value="">{{ $t('admin.noModify') }}</option>
                  <option v-for="(provider, key) in providers" :key="key" :value="key">
                    {{ provider.label }}
                  </option>
                </select>
              </label>
              <label>
                <span>{{ $t('admin.model') }}</span>
                <select v-if="currentModels.length" v-model="editForm.llm.model">
                  <option v-for="model in currentModels" :key="model" :value="model">{{ model }}</option>
                </select>
                <input v-else v-model.trim="editForm.llm.model" />
              </label>
              <label>
                <span>Base URL</span>
                <input v-model.trim="editForm.llm.base_url" />
              </label>
              <label>
                <span>{{ $t('admin.apiKey') }}</span>
                <input v-model="editForm.llm.api_key" type="password" :placeholder="$t('admin.apiKeyPlaceholder')" />
              </label>
              <label class="check-row">
                <input v-model="editForm.llm.clear" type="checkbox" />
                <span>{{ $t('admin.clearLlm') }}</span>
              </label>
              <button class="primary-btn" type="submit" :disabled="loading">
                {{ loading ? $t('admin.saving') : $t('admin.saveBtn') }}
              </button>
            </form>

            <!-- Role & active controls -->
            <div class="action-row">
              <button
                class="action-btn promote-btn"
                type="button"
                :disabled="loading || selectedUser.is_admin"
                @click="promoteUser"
              >{{ $t('admin.promoteBtn') }}</button>
              <button
                class="action-btn demote-btn"
                type="button"
                :disabled="loading || !selectedUser.is_admin"
                @click="demoteUser"
              >{{ $t('admin.demoteBtn') }}</button>
              <button
                class="action-btn"
                :class="selectedUser.is_active ? 'disable-btn' : 'enable-btn'"
                type="button"
                :disabled="loading"
                @click="toggleActive"
              >{{ selectedUser.is_active ? $t('admin.disableBtn') : $t('admin.enableBtn') }}</button>
              <button
                class="action-btn delete-btn"
                type="button"
                :disabled="loading"
                @click="confirmDelete"
              >{{ $t('admin.deleteBtn') }}</button>
            </div>

            <p v-if="message" class="success-text">{{ message }}</p>
            <p v-if="error" class="error-text">{{ error }}</p>

            <!-- Subscription override -->
            <div class="divider"></div>
            <div class="sub-mgmt">
              <p class="eyebrow">{{ $t('admin.subMgmt') }}</p>
              <p class="sub-current-line">
                {{ $t('admin.currentPlanLabel') }}：
                <span
                  class="pill"
                  :class="selectedUser.subscription?.status === 'active' ? 'sub-active-pill' : ''"
                >
                  {{ selectedUser.subscription ? selectedUser.subscription.tier_code : $t('admin.noSub2') }}
                </span>
                <span v-if="selectedUser.subscription?.stripe_subscription_id" class="sub-via">
                  {{ $t('admin.stripeSub') }}
                </span>
                <span v-else-if="selectedUser.subscription" class="sub-via">
                  {{ $t('admin.adminSub') }}
                </span>
              </p>
              <div class="inline-row sub-action-row">
                <select v-model="subForm.tierCode" class="sub-select">
                  <option value="">{{ $t('admin.revokeOption') }}</option>
                  <option v-for="tier in tiers" :key="tier.tier_code" :value="tier.tier_code">
                    {{ tier.display_name }}
                  </option>
                </select>
                <button
                  class="action-btn"
                  type="button"
                  :disabled="subLoading"
                  @click="setSubscription"
                >{{ subLoading ? $t('admin.applying') : $t('admin.applyBtn') }}</button>
              </div>
              <p class="sub-hint">{{ $t('admin.applyHint') }}</p>
              <p v-if="subMessage" class="success-text">{{ subMessage }}</p>
              <p v-if="subError" class="error-text">{{ subError }}</p>

              <!-- Refund + immediate cancellation (Stripe-backed subscriptions only) -->
              <div v-if="selectedUser.subscription?.stripe_subscription_id" class="refund-section">
                <button
                  class="action-btn delete-btn"
                  type="button"
                  :disabled="refundLoading"
                  @click="confirmRefund"
                >{{ refundLoading ? $t('admin.refunding') : $t('admin.refundBtn') }}</button>
                <p class="sub-hint">{{ $t('admin.refundHint') }}</p>
                <p v-if="refundMessage" class="success-text">{{ refundMessage }}</p>
                <p v-if="refundError" class="error-text">{{ refundError }}</p>
              </div>
            </div>
          </template>

          <div v-else class="empty-state">
            <h2>{{ $t('admin.selectUser') }}</h2>
            <p>{{ $t('admin.selectUserDesc') }}</p>
          </div>
        </section>
      </section>

      <!-- ── Version History ── -->
      <section v-if="activeTab === 'versions'" class="version-panel">
        <div class="section-title">
          <div>
            <p class="eyebrow">{{ $t('admin.versionMgmt') }}</p>
            <h2>{{ $t('admin.versionTitle') }}</h2>
          </div>
          <button class="icon-btn" type="button" @click="loadVersions">↻</button>
        </div>
        <div class="version-list">
          <article v-for="item in versions" :key="`${item.version}-${item.commit}`" class="version-card">
            <div class="version-card-header">
              <div>
                <strong>{{ item.version }}</strong>
                <span>{{ item.date }}</span>
              </div>
              <code>{{ item.commit }}</code>
            </div>
            <h3>{{ item.title }}</h3>
            <p>{{ item.summary }}</p>
            <div class="change-columns">
              <div class="change-column">
                <h4>{{ $t('admin.added') }}</h4>
                <ul>
                  <li v-for="change in item.added" :key="change">{{ change }}</li>
                  <li v-if="!item.added?.length" class="muted">{{ $t('admin.none') }}</li>
                </ul>
              </div>
              <div class="change-column">
                <h4>{{ $t('admin.modified') }}</h4>
                <ul>
                  <li v-for="change in item.modified" :key="change">{{ change }}</li>
                  <li v-if="!item.modified?.length" class="muted">{{ $t('admin.none') }}</li>
                </ul>
              </div>
              <div class="change-column">
                <h4>{{ $t('admin.deleted') }}</h4>
                <ul>
                  <li v-for="change in item.deleted" :key="change">{{ change }}</li>
                  <li v-if="!item.deleted?.length" class="muted">{{ $t('admin.none') }}</li>
                </ul>
              </div>
            </div>
          </article>
        </div>
      </section>

      <!-- ── Payment Gateway Settings ── -->
      <section v-if="activeTab === 'stripe'" class="settings-panel">
        <div class="section-title">
          <div>
            <p class="eyebrow">{{ $t('admin.paymentGateway') }}</p>
            <h2>{{ $t('admin.stripeTitle') }}</h2>
          </div>
          <button class="icon-btn" type="button" @click="loadPaymentSettings">↻</button>
        </div>

        <div v-if="paymentSettings" class="settings-grid">
          <!-- Gateway selector -->
          <div class="setting-card">
            <p class="setting-label">{{ $t('admin.gatewayLabel') }}</p>
            <select v-model="paymentForm.gateway">
              <option value="stripe">Stripe</option>
              <option value="payuni" disabled>PayUni（{{ $t('admin.comingSoon') }}）</option>
              <option value="shopline" disabled>Shopline（{{ $t('admin.comingSoon') }}）</option>
            </select>
          </div>

          <!-- Status -->
          <div class="setting-card">
            <p class="setting-label">{{ $t('admin.stripeStatus') }}</p>
            <p class="setting-value">
              <span class="pill" :class="paymentSettings.stripe.secret_key.configured ? 'ready' : ''">
                {{ paymentSettings.stripe.secret_key.configured ? $t('admin.configured') : $t('admin.notConfigured') }}
              </span>
              <span v-if="paymentSettings.stripe.secret_key.configured" class="pill mode-pill">
                {{ paymentSettings.is_test_mode ? $t('admin.testMode') : $t('admin.liveMode') }}
              </span>
            </p>
          </div>

          <!-- Secret key -->
          <div class="setting-card">
            <p class="setting-label">Secret Key</p>
            <input
              v-model.trim="paymentForm.stripe_secret_key"
              type="password"
              autocomplete="off"
              class="setting-input"
              :placeholder="keyPlaceholder(paymentSettings.stripe.secret_key)"
            />
            <p class="hint-note">{{ $t('admin.keyHint') }}</p>
            <button
              v-if="paymentSettings.stripe.secret_key.configured"
              class="link-btn"
              type="button"
              @click="clearPaymentField('stripe_secret_key')"
            >{{ $t('admin.clearKey') }}</button>
          </div>

          <!-- Webhook secret -->
          <div class="setting-card">
            <p class="setting-label">{{ $t('admin.webhookSecret') }}</p>
            <input
              v-model.trim="paymentForm.stripe_webhook_secret"
              type="password"
              autocomplete="off"
              class="setting-input"
              :placeholder="keyPlaceholder(paymentSettings.stripe.webhook_secret)"
            />
            <button
              v-if="paymentSettings.stripe.webhook_secret.configured"
              class="link-btn"
              type="button"
              @click="clearPaymentField('stripe_webhook_secret')"
            >{{ $t('admin.clearKey') }}</button>
          </div>

          <!-- Publishable key -->
          <div class="setting-card">
            <p class="setting-label">Publishable Key</p>
            <input
              v-model.trim="paymentForm.stripe_publishable_key"
              type="text"
              autocomplete="off"
              class="setting-input"
              :placeholder="keyPlaceholder(paymentSettings.stripe.publishable_key)"
            />
            <button
              v-if="paymentSettings.stripe.publishable_key.configured"
              class="link-btn"
              type="button"
              @click="clearPaymentField('stripe_publishable_key')"
            >{{ $t('admin.clearKey') }}</button>
          </div>

          <!-- Save + test connection -->
          <div class="setting-card actions-card">
            <p class="setting-label">{{ $t('admin.actionsLabel') }}</p>
            <div class="inline-row">
              <button class="action-btn" type="button" :disabled="paymentSaving" @click="savePaymentSettings">
                {{ paymentSaving ? $t('admin.saving') : $t('admin.paymentSaveBtn') }}
              </button>
              <button class="action-btn" type="button" :disabled="testConnLoading" @click="runTestConnection">
                {{ testConnLoading ? $t('admin.testingConnection') : $t('admin.testConnectionBtn') }}
              </button>
            </div>
            <p v-if="testConnResult" :class="testConnResult.success ? 'success-text' : 'error-text'">
              {{ testConnResult.message }}
            </p>
          </div>

          <!-- Webhook -->
          <div class="setting-card webhook-card">
            <p class="setting-label">{{ $t('admin.webhookUrl') }}</p>
            <div class="webhook-row">
              <code class="webhook-url">{{ paymentSettings.webhook_url }}</code>
              <button class="icon-btn copy-btn" type="button" @click="copyWebhookUrl" title="Copy">⎘</button>
            </div>
            <p class="hint-note">{{ $t('admin.webhookPasteHint') }}</p>
            <p class="hint-note">{{ $t('admin.webhookEventsHint') }}</p>
          </div>
        </div>
        <p v-else class="muted">{{ $t('admin.loadingText') }}</p>
        <p v-if="paymentMessage" class="success-text">{{ paymentMessage }}</p>
        <p v-if="paymentError" class="error-text">{{ paymentError }}</p>
      </section>

      <!-- ── Subscription Tiers ── -->
      <section v-if="activeTab === 'tiers'" class="tiers-panel">
        <div class="section-title">
          <div>
            <p class="eyebrow">{{ $t('admin.subPlansLabel') }}</p>
            <h2>{{ $t('admin.tierTitle') }}</h2>
          </div>
          <button class="icon-btn" type="button" @click="loadTiers">↻</button>
        </div>

        <div class="tier-list">
          <div v-for="tier in tiers" :key="tier.tier_code" class="tier-card">
            <div class="tier-card-header">
              <div>
                <strong class="tier-name">{{ tier.display_name }}</strong>
                <code class="tier-code">{{ tier.tier_code }}</code>
              </div>
              <span class="pill" :class="tier.is_available ? 'ready' : 'unavail-pill'">
                {{ tier.is_available ? $t('admin.available') : $t('admin.unavailable') }}
              </span>
            </div>

            <div class="tier-form">
              <!-- is_available toggle -->
              <label class="check-row">
                <input
                  type="checkbox"
                  :checked="tier.is_available"
                  @change="toggleTierAvailability(tier)"
                  :disabled="tierLoading === tier.tier_code"
                />
                <span>{{ $t('admin.enableTier') }}</span>
              </label>

              <!-- Stripe Price ID -->
              <label>
                <span>Stripe Price ID</span>
                <div class="inline-row">
                  <input
                    :value="tierEdits[tier.tier_code]?.price_id ?? tier.stripe_price_id ?? ''"
                    @input="setTierEdit(tier.tier_code, 'price_id', $event.target.value)"
                    placeholder="price_xxxxxxxxxxxx"
                    class="price-input"
                  />
                  <button
                    class="action-btn"
                    type="button"
                    :disabled="tierLoading === tier.tier_code"
                    @click="saveTierPriceId(tier)"
                  >{{ $t('admin.savePriceId') }}</button>
                </div>
              </label>

              <!-- Feature flags -->
              <label>
                <span>{{ $t('admin.flagsLabel') }}</span>
                <textarea
                  :value="tierEdits[tier.tier_code]?.flags ?? JSON.stringify(tier.feature_flags, null, 2)"
                  @input="setTierEdit(tier.tier_code, 'flags', $event.target.value)"
                  rows="5"
                  class="flags-textarea"
                  placeholder='{"max_agents": 100, "sim_runs_per_month": 10}'
                ></textarea>
                <button
                  class="action-btn"
                  type="button"
                  :disabled="tierLoading === tier.tier_code"
                  @click="saveTierFlags(tier)"
                >{{ $t('admin.saveFlagsBtn') }}</button>
              </label>

              <p v-if="tierMessages[tier.tier_code]" class="success-text">{{ tierMessages[tier.tier_code] }}</p>
              <p v-if="tierErrors[tier.tier_code]" class="error-text">{{ tierErrors[tier.tier_code] }}</p>
            </div>
          </div>
        </div>
      </section>

      <!-- ── Platform Models ── -->
      <section v-if="activeTab === 'models'" class="settings-panel">
        <div class="section-title">
          <div>
            <p class="eyebrow">{{ $t('admin.pmLabelEyebrow') }}</p>
            <h2>{{ $t('admin.pmTitle') }}</h2>
          </div>
          <button class="icon-btn" type="button" @click="loadPlatformModels">↻</button>
        </div>
        <p class="hint">{{ $t('admin.pmDesc') }}</p>

        <div class="tier-list pm-list">
          <p v-if="!platformModels.length" class="muted">{{ $t('admin.pmEmpty') }}</p>
          <div v-for="m in platformModels" :key="m.id" class="tier-card">
            <div class="tier-card-header">
              <div>
                <strong class="tier-name">{{ m.label }}</strong>
                <code class="tier-code">{{ m.provider_label }} · {{ m.model }}</code>
              </div>
              <span class="pill" :class="m.is_enabled ? 'ready' : 'unavail-pill'">
                {{ m.is_enabled ? $t('admin.pmEnabledPill') : $t('admin.pmDisabledPill') }}
              </span>
            </div>
            <p class="hint-note">{{ m.base_url }} · {{ m.api_key_hint }}</p>
            <div class="inline-row pm-actions">
              <label class="check-row">
                <input type="checkbox" :checked="m.is_enabled" :disabled="pmLoading" @change="togglePlatformModel(m)" />
                <span>{{ $t('admin.pmEnabled') }}</span>
              </label>
              <button class="action-btn" type="button" :disabled="pmLoading" @click="startEditPlatformModel(m)">{{ $t('admin.pmEdit') }}</button>
              <button class="action-btn delete-btn" type="button" :disabled="pmLoading" @click="removePlatformModel(m)">{{ $t('admin.pmDelete') }}</button>
            </div>
          </div>
        </div>

        <form class="tier-card pm-form" @submit.prevent="savePlatformModel">
          <div class="tier-card-header">
            <strong class="tier-name">{{ pmEditingId ? $t('admin.pmEditTitle') : $t('admin.pmAddTitle') }}</strong>
          </div>
          <div class="tier-form">
            <label>
              <span>{{ $t('admin.pmProvider') }}</span>
              <select v-model="pmForm.provider" @change="syncPmProvider">
                <option v-for="(provider, key) in providers" :key="key" :value="key">{{ provider.label }}</option>
              </select>
            </label>
            <label>
              <span>{{ $t('admin.pmModel') }}</span>
              <input v-model.trim="pmForm.model" list="pm-model-options" required autocomplete="off" />
              <datalist id="pm-model-options">
                <option v-for="model in pmProviderModels" :key="model" :value="model"></option>
              </datalist>
            </label>
            <label>
              <span>{{ $t('admin.pmDisplayName') }}</span>
              <input v-model.trim="pmForm.label" :placeholder="$t('admin.pmDisplayNamePh')" autocomplete="off" />
            </label>
            <label>
              <span>{{ $t('admin.pmBaseUrl') }}</span>
              <input v-model.trim="pmForm.base_url" required autocomplete="off" />
            </label>
            <label>
              <span>{{ $t('admin.pmApiKey') }}</span>
              <input
                v-model="pmForm.api_key"
                type="password"
                autocomplete="new-password"
                :required="!pmEditingId"
                :placeholder="pmEditingId ? $t('admin.pmApiKeyKeep') : ''"
              />
            </label>
            <p class="hint-note">{{ $t('admin.pmSecurityHint') }}</p>
            <label class="check-row">
              <input type="checkbox" v-model="pmForm.is_enabled" />
              <span>{{ $t('admin.pmEnabled') }}</span>
            </label>
            <div class="inline-row">
              <button class="primary-btn" type="submit" :disabled="pmLoading">
                {{ pmLoading ? $t('admin.saving') : (pmEditingId ? $t('admin.pmSave') : $t('admin.pmAdd')) }}
              </button>
              <button v-if="pmEditingId" class="action-btn" type="button" :disabled="pmLoading" @click="resetPlatformModelForm">
                {{ $t('admin.pmCancel') }}
              </button>
            </div>
          </div>
        </form>
        <p v-if="pmMessage" class="success-text">{{ pmMessage }}</p>
        <p v-if="pmError" class="error-text">{{ pmError }}</p>
      </section>

      <!-- ── Desktop licences ── -->
      <section v-if="activeTab === 'license'" class="settings-panel">
        <div class="section-title">
          <div>
            <p class="eyebrow">{{ $t('admin.licEyebrow') }}</p>
            <h2>{{ $t('admin.licTitle') }}</h2>
          </div>
          <button class="icon-btn" type="button" @click="loadLicenseAll">↻</button>
        </div>
        <p class="hint">{{ $t('admin.licDesc') }}</p>

        <div class="settings-grid">
          <div class="setting-card">
            <p class="setting-label">{{ $t('admin.licSigning') }}</p>
            <span class="pill" :class="licSettings.signing_configured ? 'ready' : 'unavail-pill'">
              {{ licSettings.signing_configured ? $t('admin.configured') : $t('admin.notConfigured') }}
            </span>
            <p v-if="!licSettings.signing_configured" class="hint-note">{{ $t('admin.licSigningHint') }}</p>
            <template v-else>
              <p class="setting-label" style="margin-top: 10px;">{{ $t('admin.licPublicKey') }}</p>
              <code class="setting-value mono lic-key">{{ licSettings.public_key }}</code>
            </template>
          </div>
          <div class="setting-card">
            <p class="setting-label">{{ $t('admin.licWebSimulation') }}</p>
            <span class="pill" :class="licSettings.web_simulation_enabled ? 'ready' : 'unavail-pill'">
              {{ licSettings.web_simulation_enabled ? $t('admin.licWebSimOn') : $t('admin.licWebSimOff') }}
            </span>
            <p class="hint-note">{{ $t('admin.licWebSimulationHint') }}</p>
          </div>
          <div class="setting-card">
            <p class="setting-label">{{ $t('admin.licMaxDevices') }}</p>
            <div class="inline-row">
              <input v-model.number="licMaxDevices" type="number" min="1" max="100" class="setting-input price-input" />
              <button class="action-btn lic-save" type="button" :disabled="licLoading" @click="saveLicenseMaxDevices">{{ $t('admin.licSave') }}</button>
            </div>
            <p class="hint-note">{{ $t('admin.licMaxDevicesHint') }}</p>
          </div>
          <div class="setting-card">
            <p class="setting-label">{{ $t('admin.licPrice') }}</p>
            <div class="inline-row">
              <input v-model="licPrice.amount" type="number" min="0" step="0.01" class="setting-input price-input" :placeholder="$t('admin.licPriceAmount')" />
              <input v-model.trim="licPrice.currency" maxlength="3" class="setting-input lic-currency" placeholder="USD" />
              <select v-model="licPrice.interval" class="setting-input lic-interval">
                <option value="month">{{ $t('admin.licIntervalMonth') }}</option>
                <option value="year">{{ $t('admin.licIntervalYear') }}</option>
              </select>
              <button class="action-btn lic-save" type="button" :disabled="licLoading" @click="saveDesktopPrice">{{ $t('admin.licSave') }}</button>
            </div>
            <p class="hint-note">{{ $t('admin.licPriceHint') }}</p>
          </div>
        </div>

        <!-- Installer / download page -->
        <form class="tier-card lic-block" @submit.prevent="saveDownloadInfo">
          <div class="tier-card-header">
            <strong class="tier-name">{{ $t('admin.licDownloadTitle') }}</strong>
          </div>
          <div class="tier-form lic-form">
            <label><span>{{ $t('admin.licVersion') }}</span><input v-model.trim="licDownload.version" placeholder="1.0.0" /></label>
            <label><span>{{ $t('admin.licReleasedAt') }}</span><input v-model.trim="licDownload.released_at" placeholder="2027-01-15" /></label>
            <label class="lic-wide"><span>{{ $t('admin.licInstallerUrl') }}</span><input v-model.trim="licDownload.installer_url" placeholder="https://.../FuturesReport-Setup.exe" /></label>
            <label><span>{{ $t('admin.licSizeMb') }}</span><input v-model="licDownload.size_mb" type="number" min="0" step="0.1" /></label>
            <label><span>SHA-256</span><input v-model.trim="licDownload.sha256" class="mono" /></label>
            <label class="lic-wide"><span>{{ $t('admin.licReleaseNotes') }}</span><textarea v-model="licDownload.release_notes" rows="3" class="flags-textarea"></textarea></label>
            <label class="lic-wide"><span>{{ $t('admin.licSourceUrl') }}</span><input v-model.trim="licDownload.source_url" /></label>
            <label class="lic-wide"><span>{{ $t('admin.licUpstreamUrl') }}</span><input v-model.trim="licDownload.upstream_url" /></label>
          </div>
          <p class="hint-note">{{ $t('admin.licSourceHint') }}</p>
          <button class="primary-btn" type="submit" :disabled="licLoading">{{ $t('admin.licSave') }}</button>
        </form>

        <!-- Model manifest -->
        <div class="tier-card lic-block">
          <div class="tier-card-header">
            <strong class="tier-name">{{ $t('admin.licModelsTitle') }}</strong>
            <code class="tier-code">GET /api/license/models</code>
          </div>
          <p class="hint-note">{{ $t('admin.licModelsHint') }}</p>
          <textarea v-model="licManifestText" rows="16" class="flags-textarea mono" spellcheck="false"></textarea>
          <div class="lic-btn-row">
            <button class="action-btn lic-save" type="button" :disabled="licLoading" @click="saveModelsManifest">{{ $t('admin.licSave') }}</button>
            <button class="action-btn lic-save" type="button" :disabled="licLoading" @click="resetModelsManifest">{{ $t('admin.licResetDefault') }}</button>
          </div>
        </div>

        <!-- Devices -->
        <div class="tier-card lic-block">
          <div class="tier-card-header">
            <strong class="tier-name">{{ $t('admin.licDevicesTitle') }}</strong>
            <button class="icon-btn" type="button" @click="loadLicenseDevices">↻</button>
          </div>
          <div class="inline-row lic-device-filter">
            <input v-model.trim="licDeviceQuery" class="setting-input" :placeholder="$t('admin.licDeviceSearch')" @keyup.enter="loadLicenseDevices" />
            <label class="check-row">
              <input v-model="licIncludeRevoked" type="checkbox" @change="loadLicenseDevices" />
              <span>{{ $t('admin.licIncludeRevoked') }}</span>
            </label>
          </div>
          <p v-if="!licDevices.length" class="muted">{{ $t('admin.licNoDevices') }}</p>
          <div v-else class="lic-table-wrap">
            <table class="lic-table">
              <thead>
                <tr>
                  <th>{{ $t('admin.usernameLabel') }}</th>
                  <th>{{ $t('admin.licDeviceName') }}</th>
                  <th>{{ $t('admin.licActivatedAt') }}</th>
                  <th>{{ $t('admin.licLastRefresh') }}</th>
                  <th>{{ $t('admin.licStatus') }}</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="d in licDevices" :key="d.id" :class="{ 'lic-revoked': d.is_revoked }">
                  <td>
                    {{ d.username }}
                    <span v-if="licSettings.user_overrides?.[d.user_id]" class="hint-note">
                      · {{ $t('admin.licUserLimit', { n: licSettings.user_overrides[d.user_id] }) }}
                    </span>
                  </td>
                  <td>{{ d.device_name || '—' }}<br /><code class="tier-code">{{ d.device_id.slice(0, 16) }}</code></td>
                  <td>{{ formatLicDate(d.activated_at) }}</td>
                  <td>{{ formatLicDate(d.last_refresh_at) }}</td>
                  <td>
                    <span v-if="d.is_revoked" class="pill unavail-pill">
                      {{ d.revoked_by === 'admin' ? $t('admin.licRevokedByAdmin') : $t('admin.licRevokedByUser') }}
                    </span>
                    <span v-else class="pill ready">{{ $t('admin.licActive') }}</span>
                  </td>
                  <td>
                    <div class="lic-actions">
                      <button v-if="!d.is_revoked" class="action-btn delete-btn" type="button" :disabled="licLoading" @click="revokeLicenseDevice(d)">{{ $t('admin.licRevoke') }}</button>
                      <button class="action-btn" type="button" :disabled="licLoading" @click="editUserDeviceLimit(d)">{{ $t('admin.licSetUserLimit') }}</button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <p v-if="licMessage" class="success-text">{{ licMessage }}</p>
        <p v-if="licError" class="error-text">{{ licError }}</p>
      </section>

      <!-- ── Social Links ── -->
      <section v-if="activeTab === 'social'" class="settings-panel">
        <div class="section-title">
          <div>
            <p class="eyebrow">{{ $t('admin.tabSocial') }}</p>
            <h2>{{ $t('admin.socialTitle') }}</h2>
          </div>
          <button class="icon-btn" type="button" @click="loadSocialLinks">↻</button>
        </div>
        <p class="hint">{{ $t('admin.socialDesc') }}</p>
        <div class="settings-grid" style="max-width: 640px;">
          <label v-for="key in SOCIAL_KEYS" :key="key" class="setting-card">
            <p class="setting-label">{{ $t(`admin.${socialLabelKey(key)}`) }}</p>
            <input v-model.trim="socialForm[key]" placeholder="https://..." class="setting-input" />
          </label>
        </div>
        <button
          class="primary-btn"
          style="margin-top: 20px;"
          type="button"
          :disabled="socialLoading"
          @click="saveSocialLinks"
        >{{ socialLoading ? $t('admin.socialSaving') : $t('admin.socialSave') }}</button>
        <p v-if="socialMessage" class="success-text" style="margin-top: 12px;">{{ socialMessage }}</p>
        <p v-if="socialError" class="error-text" style="margin-top: 12px;">{{ socialError }}</p>
      </section>
    </template>
  </main>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import {
  adminLogin,
  changeUserRole,
  createPlatformModel,
  deletePlatformModel,
  deleteUser,
  getAdminAccessToken,
  getAdminMe,
  getAdminUsers,
  getAdminSocialLinks,
  getLicenseSettings,
  listLicenseDevices,
  revokeLicenseDeviceApi,
  setUserMaxDevices,
  updateDownloadInfo,
  updateLicenseModels,
  updateLicenseSettings,
  getDashboard,
  getPaymentSettings,
  getVersionHistory,
  listAdminTiers,
  listPlatformModels,
  refundUser,
  setAdminToken,
  setUserSubscription,
  testPaymentConnection,
  toggleUserActive,
  updateAdminSocialLinks,
  updateAdminTier,
  updateAdminUser,
  updatePlatformModel,
  updatePaymentSettings,
} from '../api/admin'
import DEFAULT_PROVIDERS from '../config/providers'

const router = useRouter()
const { t }  = useI18n()
const admin  = ref(null)
const activeTab = ref('dashboard')

const tabs = [
  { id: 'dashboard', labelKey: 'tabDashboard' },
  { id: 'users',     labelKey: 'tabUsers' },
  { id: 'stripe',    labelKey: 'tabStripe' },
  { id: 'tiers',     labelKey: 'tabTiers' },
  { id: 'license',   labelKey: 'tabLicense' },
  { id: 'models',    labelKey: 'tabPlatformModels' },
  { id: 'versions',  labelKey: 'tabVersions' },
  { id: 'social',    labelKey: 'tabSocial' },
]

// Dashboard
const stats  = ref({})
const system = ref({})

// Users
const users        = ref([])
const providers    = ref({ ...DEFAULT_PROVIDERS })
const versions     = ref([])
const selectedUser = ref(null)
const loading      = ref(false)
const error        = ref('')
const message      = ref('')
const query        = ref('')

const loginForm = reactive({ username: '', password: '' })

const editForm = reactive({
  username: '',
  password: '',
  llm: { provider: '', model: '', base_url: '', api_key: '', clear: false },
})

const currentProvider = computed(() => providers.value[editForm.llm.provider] || {})
const currentModels   = computed(() => currentProvider.value.models || [])
const filteredUsers   = computed(() => {
  const kw = query.value.toLowerCase()
  if (!kw) return users.value
  return users.value.filter(u => {
    const llm = u.llm || {}
    return [u.username, u.user_id, llm.provider, llm.model]
      .filter(Boolean)
      .some(v => String(v).toLowerCase().includes(kw))
  })
})

// Payment gateway settings
const paymentSettings = ref(null)
const paymentError    = ref('')
const paymentMessage  = ref('')
const paymentSaving   = ref(false)
const paymentForm     = reactive({
  gateway: 'stripe',
  stripe_secret_key: '',
  stripe_webhook_secret: '',
  stripe_publishable_key: '',
})
const testConnLoading = ref(false)
const testConnResult  = ref(null)   // { success, message }

// Tier management
const tiers       = ref([])
const tierEdits   = reactive({})   // { [tier_code]: { price_id, flags } }
const tierLoading = ref('')        // tier_code currently saving
const tierMessages = reactive({})
const tierErrors   = reactive({})

// Platform models (site-provided LLM APIs shown to Premium subscribers)
const platformModels  = ref([])
const pmEditingId     = ref(null)
const pmLoading       = ref(false)
const pmMessage       = ref('')
const pmError         = ref('')
const pmForm          = reactive({
  provider: 'openai', model: 'gpt-6-luna', label: '',
  base_url: 'https://api.openai.com/v1', api_key: '', is_enabled: true,
})
const pmProviderModels = computed(() => providers.value[pmForm.provider]?.models || [])

const syncPmProvider = () => {
  const provider = providers.value[pmForm.provider]
  if (!provider) return
  pmForm.model    = provider.default_model || provider.models?.[0] || ''
  pmForm.base_url = provider.base_url || ''
}

const resetPlatformModelForm = () => {
  pmEditingId.value = null
  pmForm.provider = 'openai'
  pmForm.label    = ''
  pmForm.api_key  = ''
  pmForm.is_enabled = true
  syncPmProvider()
}

const loadPlatformModels = async () => {
  pmError.value = ''
  try {
    const res = await listPlatformModels()
    platformModels.value = res.data?.models || []
  } catch (err) {
    pmError.value = err.message || t('admin.pmLoadFailed')
  }
}

const startEditPlatformModel = (m) => {
  pmEditingId.value = m.id
  pmForm.provider   = m.provider
  pmForm.model      = m.model
  pmForm.label      = m.label === m.model ? '' : m.label
  pmForm.base_url   = m.base_url
  pmForm.api_key    = ''
  pmForm.is_enabled = m.is_enabled
  pmMessage.value = ''
  pmError.value   = ''
}

const savePlatformModel = async () => {
  pmLoading.value = true
  pmMessage.value = ''
  pmError.value   = ''
  try {
    const payload = {
      provider: pmForm.provider,
      model: pmForm.model,
      label: pmForm.label,
      base_url: pmForm.base_url,
      is_enabled: pmForm.is_enabled,
    }
    if (pmForm.api_key) payload.api_key = pmForm.api_key
    if (pmEditingId.value) {
      await updatePlatformModel(pmEditingId.value, payload)
      pmMessage.value = t('admin.pmUpdated')
    } else {
      if (!pmForm.api_key) {
        pmError.value = t('admin.pmKeyRequired')
        return
      }
      await createPlatformModel(payload)
      pmMessage.value = t('admin.pmAdded')
    }
    resetPlatformModelForm()
    await loadPlatformModels()
  } catch (err) {
    pmError.value = err.message
  } finally {
    pmLoading.value = false
  }
}

const togglePlatformModel = async (m) => {
  pmLoading.value = true
  pmMessage.value = ''
  pmError.value   = ''
  try {
    await updatePlatformModel(m.id, { is_enabled: !m.is_enabled })
    await loadPlatformModels()
  } catch (err) {
    pmError.value = err.message
  } finally {
    pmLoading.value = false
  }
}

const removePlatformModel = async (m) => {
  if (!window.confirm(t('admin.pmConfirmDelete', { name: m.label }))) return
  pmLoading.value = true
  pmMessage.value = ''
  pmError.value   = ''
  try {
    await deletePlatformModel(m.id)
    if (pmEditingId.value === m.id) resetPlatformModelForm()
    pmMessage.value = t('admin.pmDeleted')
    await loadPlatformModels()
  } catch (err) {
    pmError.value = err.message
  } finally {
    pmLoading.value = false
  }
}

// User subscription override (admin)
const subLoading = ref(false)
const subMessage = ref('')
const subError   = ref('')
const subForm    = reactive({ tierCode: '' })

// Refund + immediate cancellation (Stripe-backed subscriptions only)
const refundLoading = ref(false)
const refundMessage = ref('')
const refundError   = ref('')

// Social links
const SOCIAL_KEYS = ['social_facebook', 'social_x', 'social_instagram', 'social_threads', 'social_github']
const socialLabelKey = (key) => key.replace(/_([a-z])/g, (_, c) => c.toUpperCase())
const socialForm    = reactive({ social_facebook: '', social_x: '', social_instagram: '', social_threads: '', social_github: '' })
const socialLoading = ref(false)
const socialMessage = ref('')
const socialError   = ref('')

// ── Desktop licences ────────────────────────────────────────────────────────

const licSettings       = ref({})
const licMaxDevices     = ref(2)
const licDownload       = reactive({
  version: '', installer_url: '', sha256: '', size_mb: '', released_at: '',
  release_notes: '', source_url: '', upstream_url: '',
})
const licPrice          = reactive({ amount: '', currency: 'USD', interval: 'month' })
const licManifestText   = ref('')
const licDevices        = ref([])
const licDeviceQuery    = ref('')
const licIncludeRevoked = ref(false)
const licLoading        = ref(false)
const licMessage        = ref('')
const licError          = ref('')

const licFlash = (msg, isError = false) => {
  licMessage.value = isError ? '' : msg
  licError.value   = isError ? msg : ''
}

const formatLicDate = (iso) => (iso ? new Date(iso).toLocaleString() : '—')

const applyLicenseSettings = (data) => {
  licSettings.value     = data || {}
  licMaxDevices.value   = data?.max_devices ?? 2
  Object.assign(licDownload, data?.download || {})
  if (licDownload.size_mb == null) licDownload.size_mb = ''
  licManifestText.value = JSON.stringify(data?.models_manifest || {}, null, 2)
}

const loadLicenseSettings = async () => {
  try {
    const res = await getLicenseSettings()
    applyLicenseSettings(res.data)
  } catch (err) {
    licFlash(err.message || t('admin.licLoadFailed'), true)
  }
}

const loadDesktopPrice = async () => {
  try {
    const res = await listAdminTiers()
    tiers.value = res.data?.tiers || []
    const flags = tiers.value.find(tier => tier.tier_code === 'desktop')?.feature_flags || {}
    licPrice.amount   = flags.price_amount ?? ''
    licPrice.currency = flags.price_currency || 'USD'
    licPrice.interval = flags.price_interval || 'month'
  } catch {
    // the tiers tab shows its own error
  }
}

const loadLicenseDevices = async () => {
  try {
    const res = await listLicenseDevices({
      q: licDeviceQuery.value,
      include_revoked: licIncludeRevoked.value ? '1' : '0',
    })
    licDevices.value = res.data?.devices || []
  } catch (err) {
    licFlash(err.message || t('admin.licLoadFailed'), true)
  }
}

const loadLicenseAll = () => {
  licFlash('')
  loadLicenseSettings()
  loadDesktopPrice()
  loadLicenseDevices()
}

const withLicenseLoading = async (fn) => {
  licLoading.value = true
  licFlash('')
  try {
    await fn()
  } catch (err) {
    licFlash(err.message || t('admin.saveFailed'), true)
  } finally {
    licLoading.value = false
  }
}

const saveLicenseMaxDevices = () => withLicenseLoading(async () => {
  const res = await updateLicenseSettings({ max_devices: licMaxDevices.value })
  applyLicenseSettings(res.data)
  licFlash(t('admin.savedConfirm'))
})

const saveDesktopPrice = () => withLicenseLoading(async () => {
  const flags = { ...(tiers.value.find(tier => tier.tier_code === 'desktop')?.feature_flags || {}) }
  if (licPrice.amount === '' || licPrice.amount == null) {
    delete flags.price_amount
  } else {
    flags.price_amount = Number(licPrice.amount)
  }
  flags.price_currency = (licPrice.currency || 'USD').toUpperCase()
  flags.price_interval = licPrice.interval
  await updateAdminTier('desktop', { feature_flags: flags })
  await loadDesktopPrice()
  licFlash(t('admin.savedConfirm'))
})

const saveDownloadInfo = () => withLicenseLoading(async () => {
  await updateDownloadInfo({ ...licDownload })
  await loadLicenseSettings()
  licFlash(t('admin.savedConfirm'))
})

const saveModelsManifest = () => withLicenseLoading(async () => {
  let manifest
  try {
    manifest = JSON.parse(licManifestText.value)
  } catch {
    throw new Error(t('admin.flagsJsonError'))
  }
  await updateLicenseModels({ manifest })
  await loadLicenseSettings()
  licFlash(t('admin.savedConfirm'))
})

const resetModelsManifest = () => {
  if (!window.confirm(t('admin.licConfirmReset'))) return
  withLicenseLoading(async () => {
    await updateLicenseModels({ reset: true })
    await loadLicenseSettings()
    licFlash(t('admin.savedConfirm'))
  })
}

const revokeLicenseDevice = (device) => {
  if (!window.confirm(t('admin.licConfirmRevoke', { name: device.device_name || device.device_id, user: device.username }))) return
  withLicenseLoading(async () => {
    await revokeLicenseDeviceApi(device.id)
    await loadLicenseDevices()
    licFlash(t('admin.licRevoked'))
  })
}

const editUserDeviceLimit = (device) => {
  const current = licSettings.value.user_overrides?.[device.user_id] ?? ''
  const input = window.prompt(t('admin.licUserLimitPrompt', { user: device.username, n: licSettings.value.max_devices }), String(current))
  if (input === null) return
  const value = input.trim() === '' ? null : Number(input.trim())
  withLicenseLoading(async () => {
    await setUserMaxDevices(device.user_id, value)
    await loadLicenseSettings()
    licFlash(t('admin.savedConfirm'))
  })
}

// Auto-load tab data when switching
watch(activeTab, (tab) => {
  if (tab === 'dashboard') loadDashboard()
  if (tab === 'users')     { loadUsers(); loadTiers() }
  if (tab === 'stripe')    loadPaymentSettings()
  if (tab === 'tiers')     loadTiers()
  if (tab === 'models')    loadPlatformModels()
  if (tab === 'versions')  loadVersions()
  if (tab === 'social')    loadSocialLinks()
  if (tab === 'license')   loadLicenseAll()
})

// ── Login ────────────────────────────────────────────────────────────────────

const submitAdminLogin = async () => {
  loading.value = true
  error.value   = ''
  try {
    const res = await adminLogin(loginForm)
    setAdminToken(res.data?.token)
    admin.value = res.data?.admin
    loginForm.password = ''
    await loadDashboard()
  } catch (err) {
    error.value = err.message || t('admin.loginFailed')
  } finally {
    loading.value = false
  }
}

const loadAdminSession = async () => {
  if (!getAdminAccessToken()) return
  try {
    const res = await getAdminMe()
    admin.value = res.data?.admin
    await loadDashboard()
  } catch {
    setAdminToken('')
    admin.value = null
  }
}

const logoutAdmin = () => {
  setAdminToken('')
  admin.value    = null
  activeTab.value = 'dashboard'
  users.value    = []
  versions.value = []
  stats.value    = {}
  system.value   = {}
  selectedUser.value = null
}

// ── Dashboard ────────────────────────────────────────────────────────────────

const loadDashboard = async () => {
  try {
    const res    = await getDashboard()
    stats.value  = res.data?.stats  || {}
    system.value = res.data?.system || {}
  } catch (err) {
    error.value = err.message || t('admin.loadDashboardFailed')
  }
}

// ── Users ────────────────────────────────────────────────────────────────────

const loadUsers = async () => {
  loading.value = true
  error.value   = ''
  try {
    const res       = await getAdminUsers()
    users.value = res.data?.users || []
    // Always use hardcoded providers to avoid stale data from old deployments.
    if (selectedUser.value) {
      const refreshed = users.value.find(u => u.user_id === selectedUser.value.user_id)
      if (refreshed) selectUser(refreshed)
    }
  } catch (err) {
    error.value = err.message || t('admin.loadUsersFailed')
  } finally {
    loading.value = false
  }
}

const loadVersions = async () => {
  try {
    const res    = await getVersionHistory()
    versions.value = res.data?.versions || []
  } catch (err) {
    error.value = err.message || t('admin.loadVersionsFailed')
  }
}

const loadSocialLinks = async () => {
  try {
    const res = await getAdminSocialLinks()
    const data = res.data || {}
    SOCIAL_KEYS.forEach(k => { socialForm[k] = data[k] || '' })
  } catch (err) {
    socialError.value = err.message || t('admin.loadSocialFailed')
  }
}

const saveSocialLinks = async () => {
  const urlRe = /^(https?:\/\/).+/
  for (const k of SOCIAL_KEYS) {
    const v = socialForm[k]
    if (v && !urlRe.test(v)) {
      socialError.value = t('admin.socialInvalidUrl')
      return
    }
  }
  socialLoading.value = true
  socialMessage.value = ''
  socialError.value   = ''
  try {
    const payload = {}
    SOCIAL_KEYS.forEach(k => { payload[k] = socialForm[k] })
    await updateAdminSocialLinks(payload)
    socialMessage.value = t('admin.socialSaved')
  } catch (err) {
    socialError.value = err.message || t('admin.socialSaveFailed')
  } finally {
    socialLoading.value = false
  }
}

const selectUser = (user) => {
  selectedUser.value         = user
  editForm.username          = user.username || ''
  editForm.password          = ''
  editForm.llm.provider      = user.llm?.provider  || ''
  editForm.llm.model         = user.llm?.model      || ''
  editForm.llm.base_url      = user.llm?.base_url   || ''
  editForm.llm.api_key       = ''
  editForm.llm.clear         = false
  message.value              = ''
  error.value                = ''
  subForm.tierCode           = user.subscription?.tier_code || ''
  subMessage.value           = ''
  subError.value             = ''
  refundMessage.value        = ''
  refundError.value          = ''
}

const setSubscription = async () => {
  if (!selectedUser.value) return
  subLoading.value = true
  subMessage.value = ''
  subError.value   = ''
  try {
    const res = await setUserSubscription(selectedUser.value.user_id, subForm.tierCode || null)
    _refreshUser(res.data)
    subMessage.value = subForm.tierCode
      ? t('admin.setTierTo', { tier: subForm.tierCode })
      : t('admin.revokedSub')
  } catch (err) {
    subError.value = err.message || t('admin.operationFailed')
  } finally {
    subLoading.value = false
  }
}

const syncProviderDefaults = () => {
  const p = currentProvider.value
  if (!p) return
  editForm.llm.model    = p.default_model || p.models?.[0] || editForm.llm.model
  editForm.llm.base_url = p.base_url      || editForm.llm.base_url
}

const _refreshUser = (updated) => {
  const pub = updated?.user || updated
  users.value = users.value.map(u => u.user_id === pub.user_id ? pub : u)
  if (selectedUser.value?.user_id === pub.user_id) selectUser(pub)
}

const saveUser = async () => {
  if (!selectedUser.value) return
  loading.value = true
  error.value   = ''
  message.value = ''
  try {
    const payload = {
      username: editForm.username,
      password: editForm.password || undefined,
      llm: {
        provider: editForm.llm.provider,
        model:    editForm.llm.model,
        base_url: editForm.llm.base_url,
        api_key:  editForm.llm.api_key || undefined,
        clear:    editForm.llm.clear,
      },
    }
    const res = await updateAdminUser(selectedUser.value.user_id, payload)
    _refreshUser(res.data)
    message.value = t('admin.saved')
  } catch (err) {
    error.value = err.message || t('admin.saveFailed')
  } finally {
    loading.value = false
  }
}

const promoteUser = async () => {
  if (!selectedUser.value) return
  loading.value = true
  error.value   = ''
  message.value = ''
  try {
    const res = await changeUserRole(selectedUser.value.user_id, 'admin')
    _refreshUser(res.data)
    message.value = t('admin.promoted')
  } catch (err) {
    error.value = err.message || t('admin.operationFailed')
  } finally {
    loading.value = false
  }
}

const demoteUser = async () => {
  if (!selectedUser.value) return
  if (!confirm(t('admin.confirmDemote', { username: selectedUser.value.username }))) return
  loading.value = true
  error.value   = ''
  message.value = ''
  try {
    const res = await changeUserRole(selectedUser.value.user_id, 'user')
    _refreshUser(res.data)
    message.value = t('admin.demoted')
  } catch (err) {
    error.value = err.message || t('admin.operationFailed')
  } finally {
    loading.value = false
  }
}

const toggleActive = async () => {
  if (!selectedUser.value) return
  const newState = !selectedUser.value.is_active
  loading.value  = true
  error.value    = ''
  message.value  = ''
  try {
    const res = await toggleUserActive(selectedUser.value.user_id, newState)
    _refreshUser(res.data)
    message.value = newState ? t('admin.accountEnabled') : t('admin.accountDisabled')
  } catch (err) {
    error.value = err.message || t('admin.operationFailed')
  } finally {
    loading.value = false
  }
}

const confirmDelete = async () => {
  if (!selectedUser.value) return
  if (!confirm(t('admin.confirmDelete', { username: selectedUser.value.username }))) return
  loading.value = true
  error.value   = ''
  message.value = ''
  try {
    await deleteUser(selectedUser.value.user_id)
    users.value       = users.value.filter(u => u.user_id !== selectedUser.value.user_id)
    selectedUser.value = null
    message.value     = t('admin.userDeleted')
  } catch (err) {
    error.value = err.message || t('admin.saveFailed')
  } finally {
    loading.value = false
  }
}

const confirmRefund = async () => {
  if (!selectedUser.value) return
  const reason = prompt(t('admin.confirmRefundPrompt', { username: selectedUser.value.username }))
  if (reason === null) return
  const trimmedReason = reason.trim()
  if (!trimmedReason) {
    refundError.value = t('admin.refundReasonRequired')
    return
  }

  refundLoading.value = true
  refundMessage.value = ''
  refundError.value   = ''
  try {
    const res = await refundUser(selectedUser.value.user_id, trimmedReason)
    await loadUsers()
    refundMessage.value = res.data?.requires_manual_action
      ? t('admin.refundSuccessManualAction')
      : t('admin.refundSuccess')
  } catch (err) {
    refundError.value = err.message || t('admin.refundFailed')
  } finally {
    refundLoading.value = false
  }
}

// ── Payment Gateway Settings ─────────────────────────────────────────────────

const keyPlaceholder = (entry) => {
  if (!entry) return ''
  if (!entry.configured) return t('admin.notSet')
  const sourceLabel = entry.source === 'db' ? t('admin.sourceDb') : t('admin.sourceEnv')
  return `${entry.hint} (${sourceLabel})`
}

const loadPaymentSettings = async () => {
  paymentError.value = ''
  try {
    const res = await getPaymentSettings()
    paymentSettings.value = res.data
    paymentForm.gateway = res.data.gateway
    paymentForm.stripe_secret_key      = ''
    paymentForm.stripe_webhook_secret  = ''
    paymentForm.stripe_publishable_key = ''
    testConnResult.value = null
  } catch (err) {
    paymentError.value = err.message || t('admin.loadPaymentFailed')
  }
}

const savePaymentSettings = async () => {
  paymentSaving.value = true
  paymentError.value   = ''
  paymentMessage.value = ''
  try {
    const payload = {}
    if (paymentForm.gateway !== paymentSettings.value?.gateway) payload.gateway = paymentForm.gateway
    if (paymentForm.stripe_secret_key)      payload.stripe_secret_key      = paymentForm.stripe_secret_key
    if (paymentForm.stripe_webhook_secret)  payload.stripe_webhook_secret  = paymentForm.stripe_webhook_secret
    if (paymentForm.stripe_publishable_key) payload.stripe_publishable_key = paymentForm.stripe_publishable_key

    if (Object.keys(payload).length === 0) {
      paymentMessage.value = t('admin.noPaymentChanges')
      return
    }
    await updatePaymentSettings(payload)
    paymentMessage.value = t('admin.paymentSaved')
    await loadPaymentSettings()
  } catch (err) {
    paymentError.value = err.message || t('admin.saveFailed')
  } finally {
    paymentSaving.value = false
  }
}

const clearPaymentField = async (fieldKey) => {
  paymentSaving.value = true
  paymentError.value   = ''
  paymentMessage.value = ''
  try {
    await updatePaymentSettings({ [fieldKey]: '' })
    paymentMessage.value = t('admin.paymentCleared')
    await loadPaymentSettings()
  } catch (err) {
    paymentError.value = err.message || t('admin.saveFailed')
  } finally {
    paymentSaving.value = false
  }
}

const runTestConnection = async () => {
  testConnLoading.value = true
  testConnResult.value  = null
  paymentError.value    = ''
  try {
    const res = await testPaymentConnection()
    testConnResult.value = res.data
  } catch (err) {
    paymentError.value = err.message || t('admin.testConnectionFailed')
  } finally {
    testConnLoading.value = false
  }
}

const copyWebhookUrl = () => {
  const url = paymentSettings.value?.webhook_url
  if (!url) return
  navigator.clipboard.writeText(url).catch(() => {})
}

// ── Subscription Tiers ───────────────────────────────────────────────────────

const loadTiers = async () => {
  try {
    const res = await listAdminTiers()
    tiers.value = res.data?.tiers || []
  } catch (err) {
    error.value = err.message || t('admin.loadTiersFailed')
  }
}

const setTierEdit = (code, field, value) => {
  if (!tierEdits[code]) tierEdits[code] = {}
  tierEdits[code][field] = value
}

const _saveTier = async (tier, payload) => {
  tierLoading.value = tier.tier_code
  tierMessages[tier.tier_code] = ''
  tierErrors[tier.tier_code]   = ''
  try {
    const res = await updateAdminTier(tier.tier_code, payload)
    const updated = res.data?.tier
    tiers.value = tiers.value.map(t =>
      t.tier_code === tier.tier_code ? updated : t
    )
    tierMessages[tier.tier_code] = t('admin.savedConfirm')
  } catch (err) {
    tierErrors[tier.tier_code] = err.message || t('admin.saveFailed')
  } finally {
    tierLoading.value = ''
  }
}

const toggleTierAvailability = (tier) => {
  _saveTier(tier, { is_available: !tier.is_available })
}

const saveTierPriceId = (tier) => {
  const price_id = (tierEdits[tier.tier_code]?.price_id ?? tier.stripe_price_id ?? '').trim()
  _saveTier(tier, { stripe_price_id: price_id })
}

const saveTierFlags = (tier) => {
  const raw = tierEdits[tier.tier_code]?.flags ?? JSON.stringify(tier.feature_flags)
  let parsed
  try {
    parsed = JSON.parse(raw)
  } catch {
    tierErrors[tier.tier_code] = t('admin.flagsJsonError')
    return
  }
  _saveTier(tier, { feature_flags: parsed })
}

onMounted(loadAdminSession)
</script>

<style scoped>
.admin-page {
  min-height: 100vh;
  padding: 24px 32px 32px;
  background: #f6f6f1;
  color: #111;
  font-family: 'JetBrains Mono', 'Noto Sans TC', monospace;
}

.admin-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  margin-bottom: 20px;
}

.admin-header h1,
.section-title h2,
.login-panel h2,
.empty-state h2 {
  margin: 0;
  letter-spacing: 0;
}

.eyebrow {
  margin: 0 0 4px;
  color: #666;
  font-size: 11px;
  font-weight: 800;
  text-transform: uppercase;
}

.icon-btn, .logout-btn, .primary-btn {
  border: 1px solid #111;
  background: #fff;
  color: #111;
  font-weight: 800;
  cursor: pointer;
  font-family: inherit;
}

.icon-btn { width: 38px; height: 38px; }
.logout-btn  { min-height: 38px; padding: 0 14px; }

/* ── Tabs ── */
.tab-bar {
  display: flex;
  gap: 0;
  border: 1px solid #111;
  background: #fff;
  margin-bottom: 18px;
  width: fit-content;
}

.tab-btn {
  padding: 10px 22px;
  border: none;
  border-right: 1px solid #111;
  background: transparent;
  color: #111;
  font-family: inherit;
  font-size: 13px;
  font-weight: 800;
  cursor: pointer;
  transition: background 0.12s;
}

.tab-btn:last-child { border-right: none; }
.tab-btn.active { background: #111; color: #fff; }
.tab-btn:hover:not(.active) { background: #f0f0eb; }

/* ── Dashboard ── */
.dashboard-panel { padding: 4px 0; }

.stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  gap: 14px;
  margin-bottom: 16px;
}

.stat-card {
  border: 1px solid #111;
  background: #fff;
  box-shadow: 4px 4px 0 #111;
  padding: 18px 16px;
  text-align: center;
}

.stat-value {
  margin: 0 0 6px;
  font-size: 36px;
  font-weight: 800;
  line-height: 1;
  color: #03bf65;
}

.stat-label {
  margin: 0;
  font-size: 12px;
  font-weight: 800;
  color: #555;
  text-transform: uppercase;
}

.refresh-btn {
  width: auto;
  padding: 0 16px;
  min-height: 38px;
}

/* ── Login ── */
.login-panel {
  max-width: 420px;
  padding: 20px;
  border: 1px solid #111;
  background: #fff;
  box-shadow: 6px 6px 0 #111;
}

/* ── User layout ── */
.admin-layout {
  display: grid;
  grid-template-columns: minmax(280px, 360px) minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}

.user-list, .editor-panel, .version-panel {
  border: 1px solid #111;
  background: #fff;
  box-shadow: 6px 6px 0 #111;
}

.user-list, .editor-panel { padding: 18px; }
.version-panel { padding: 18px; }

.section-title {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 16px;
}

.header-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  justify-content: flex-end;
}

.form-grid, .editor-form { display: grid; gap: 14px; }

label {
  display: grid;
  gap: 6px;
  font-size: 12px;
  font-weight: 800;
}

input, select {
  width: 100%;
  min-height: 38px;
  border: 1px solid #111;
  border-radius: 0;
  padding: 8px 10px;
  background: #fff;
  color: #111;
  font: inherit;
  font-size: 13px;
}

.primary-btn {
  min-height: 40px;
  background: #111;
  color: #fff;
}

.primary-btn:disabled { opacity: 0.55; cursor: wait; }

/* ── Action buttons ── */
.action-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid #eee;
}

.action-btn {
  flex: 1 1 auto;
  min-height: 36px;
  padding: 0 12px;
  border: 1px solid #111;
  background: #fff;
  color: #111;
  font: inherit;
  font-size: 12px;
  font-weight: 800;
  cursor: pointer;
}

.action-btn:disabled { opacity: 0.4; cursor: not-allowed; }

.promote-btn  { border-color: #1a936f; color: #116249; }
.promote-btn:hover:not(:disabled) { background: #f1faf6; }

.demote-btn   { border-color: #888; color: #555; }
.demote-btn:hover:not(:disabled) { background: #f8f8f8; }

.disable-btn  { border-color: #c97c2e; color: #7a4a10; }
.disable-btn:hover:not(:disabled) { background: #fdf6ec; }

.enable-btn   { border-color: #1a936f; color: #116249; }
.enable-btn:hover:not(:disabled)  { background: #f1faf6; }

.delete-btn   { border-color: #d64545; color: #8c1f1f; }
.delete-btn:hover:not(:disabled)  { background: #fff7f7; }

/* ── User list ── */
.hint, .empty-state p { color: #666; font-size: 13px; line-height: 1.6; }
.search-box { margin-bottom: 14px; }

.users-table {
  display: grid;
  gap: 8px;
  max-height: calc(100vh - 280px);
  overflow: auto;
}

.user-row {
  min-height: 68px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px;
  border: 1px solid #ddd;
  background: #fff;
  color: #111;
  text-align: left;
  cursor: pointer;
  font-family: inherit;
}

.user-row.active   { border-color: #111; box-shadow: 3px 3px 0 #111; }
.user-row.inactive { opacity: 0.55; }

.user-row small {
  display: block;
  max-width: 180px;
  margin-top: 4px;
  color: #777;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.badges { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }

/* ── Pills ── */
.pill {
  flex: none;
  padding: 3px 7px;
  border: 1px solid #d64545;
  color: #8c1f1f;
  background: #fff7f7;
  font-size: 11px;
  font-weight: 800;
}

.pill.ready {
  border-color: #1a936f;
  color: #116249;
  background: #f1faf6;
}

.admin-pill {
  border-color: #2563eb;
  color: #1e40af;
  background: #eff6ff;
}

.inactive-pill {
  border-color: #c97c2e;
  color: #7a4a10;
  background: #fdf6ec;
}

/* ── Misc ── */
.divider { height: 1px; background: #111; opacity: 0.18; }
.check-row { grid-template-columns: auto 1fr; align-items: center; }
.check-row input { width: 16px; min-height: 16px; }

.error-text, .success-text { margin-top: 12px; font-size: 13px; font-weight: 800; }
.error-text   { color: #d64545; }
.success-text { color: #116249; }

.empty-state {
  min-height: 360px;
  display: grid;
  align-content: center;
  justify-items: center;
  text-align: center;
}

/* ── Version history ── */
.version-list { display: grid; gap: 12px; }

.version-card {
  border: 1px solid #ddd;
  padding: 14px;
  background: #fff;
}

.version-card-header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.version-card-header div { display: flex; align-items: center; gap: 10px; }
.version-card-header span, .version-card p, .muted { color: #666; }

.version-card code {
  padding: 3px 6px;
  border: 1px solid #ddd;
  background: #f6f6f1;
  font-size: 12px;
}

.version-card h3 { margin: 0 0 8px; font-size: 18px; }
.version-card p  { margin: 0 0 12px; line-height: 1.6; }

.change-columns {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.change-column { border-top: 1px solid #eee; padding-top: 10px; }
.change-column h4 { margin: 0 0 8px; font-size: 12px; }
.change-column ul { margin: 0; padding-left: 18px; color: #222; font-size: 13px; line-height: 1.5; }

/* ── Stripe Settings ── */
.settings-panel, .tiers-panel {
  border: 1px solid #111;
  background: #fff;
  box-shadow: 6px 6px 0 #111;
  padding: 18px;
}

.settings-grid {
  display: grid;
  gap: 12px;
}

.setting-card {
  border: 1px solid #ddd;
  padding: 14px;
  background: #f6f6f1;
}

.setting-label {
  margin: 0 0 6px;
  font-size: 11px;
  font-weight: 800;
  text-transform: uppercase;
  color: #666;
}

.setting-value {
  margin: 0;
  font-size: 14px;
  font-weight: 800;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.mono { font-family: 'JetBrains Mono', monospace; }

.webhook-card { grid-column: 1 / -1; }

.webhook-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.webhook-url {
  flex: 1;
  padding: 8px 10px;
  border: 1px solid #111;
  background: #fff;
  font-size: 12px;
  overflow-x: auto;
  white-space: nowrap;
}

.copy-btn { flex: none; }

.env-card { grid-column: 1 / -1; }

.env-block {
  margin: 8px 0;
  padding: 12px;
  border: 1px solid #ddd;
  background: #111;
  color: #03bf65;
  font-size: 12px;
  font-family: 'JetBrains Mono', monospace;
  line-height: 1.7;
  overflow-x: auto;
}

.hint-note {
  margin: 4px 0 0;
  font-size: 11px;
  color: #888;
  font-weight: 400;
}

.mode-pill {
  border-color: #2563eb;
  color: #1e40af;
  background: #eff6ff;
}

.link-btn {
  margin-top: 6px;
  border: none;
  background: none;
  padding: 0;
  font: inherit;
  font-size: 11px;
  font-weight: 700;
  color: #888;
  text-decoration: underline;
  cursor: pointer;
  align-self: flex-start;
}
.link-btn:hover { color: #111; }

.actions-card { grid-column: 1 / -1; }
.actions-card .inline-row { margin-bottom: 8px; }

/* ── Tier Management ── */
.tier-list {
  display: grid;
  gap: 14px;
}

.tier-card {
  border: 1px solid #ddd;
  background: #f6f6f1;
  padding: 16px;
}

.tier-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 16px;
}

.tier-name {
  font-size: 18px;
  font-weight: 800;
}

.tier-code {
  margin-left: 8px;
  padding: 2px 6px;
  border: 1px solid #ddd;
  background: #fff;
  font-size: 12px;
  color: #666;
}

.tier-form {
  display: grid;
  gap: 14px;
}

.inline-row {
  display: flex;
  gap: 8px;
  align-items: stretch;
}

.price-input {
  flex: 1;
}

.flags-textarea {
  width: 100%;
  border: 1px solid #111;
  padding: 8px 10px;
  font: inherit;
  font-size: 12px;
  font-family: 'JetBrains Mono', monospace;
  background: #fff;
  color: #111;
  resize: vertical;
  display: block;
  margin-bottom: 8px;
}

.pm-list { margin-bottom: 14px; }
.pm-actions { flex-wrap: wrap; align-items: center; margin-top: 10px; }
.pm-actions .check-row { flex: 1 1 220px; }
.pm-form { margin-top: 14px; }

.unavail-pill {
  border-color: #c97c2e;
  color: #7a4a10;
  background: #fdf6ec;
}

/* ── Subscription pills (user list) ── */
.sub-active-pill {
  border-color: #1a936f;
  color: #116249;
  background: #f1faf6;
  text-transform: uppercase;
  font-size: 10px;
}

.sub-none-pill {
  border-color: #ccc;
  color: #888;
  background: #f5f5f5;
  font-size: 10px;
}

/* ── Subscription override (editor) ── */
.sub-mgmt {
  display: grid;
  gap: 10px;
  padding-top: 4px;
}

.sub-current-line {
  margin: 0;
  font-size: 13px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sub-via {
  font-size: 11px;
  color: #888;
}

.sub-action-row {
  align-items: stretch;
}

.sub-select {
  flex: 1;
  border: 1px solid #111;
  background: #fff;
  color: #111;
  padding: 0 8px;
  font: inherit;
  font-size: 13px;
  height: 38px;
}

.sub-hint {
  margin: 0;
  font-size: 11px;
  color: #888;
}

.refund-section {
  display: grid;
  gap: 6px;
  margin-top: 6px;
  padding-top: 10px;
  border-top: 1px dashed rgba(17, 17, 17, 0.18);
}

@media (max-width: 860px) {
  .admin-page    { padding: 76px 14px 24px; }
  .admin-layout  { grid-template-columns: 1fr; }
  .change-columns { grid-template-columns: 1fr; }
  .stat-grid     { grid-template-columns: repeat(2, 1fr); }
  .tab-bar       { width: 100%; overflow-x: auto; }
  .tab-btn       { flex: none; white-space: nowrap; }
}
/* Desktop licences */
.lic-key { word-break: break-all; font-size: 12px; }
.lic-save { flex: none; min-width: 96px; }
.lic-block { margin-top: 18px; }
.lic-form { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.lic-form .lic-wide { grid-column: 1 / -1; }
.lic-currency { width: 70px; }
.lic-interval { width: 90px; }
.lic-device-filter { margin-bottom: 12px; align-items: center; }
.lic-device-filter .setting-input { flex: 1 1 240px; }
.lic-table-wrap { overflow-x: auto; }
.lic-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.lic-table th, .lic-table td { padding: 8px 10px; border-bottom: 1px solid #e3e3dc; text-align: left; vertical-align: top; }
.lic-table th { font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; color: #666; }
.lic-revoked td { color: #999; }
.lic-actions { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
.lic-actions .action-btn { width: auto; white-space: nowrap; padding: 0 10px; }
.lic-table .pill { white-space: nowrap; }
.lic-btn-row { display: flex; gap: 8px; margin-top: 10px; }
@media (max-width: 640px) {
  .lic-form { grid-template-columns: 1fr; }
}
</style>
