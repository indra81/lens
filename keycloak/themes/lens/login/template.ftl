<#--
  The page layout for every login page. It renders plain HTML that works without JavaScript
  (resources/css/fallback.css); the Vue app (resources/dist/login.js) then reads the parts by id
  and shows them in a Vuetify card over the background picture. Same macro and sections as
  Keycloak's own template.ftl, so all of Keycloak's pages use it.
-->
<#macro registrationLayout bodyClass="" displayInfo=false displayMessage=true displayRequiredFields=false>
<!DOCTYPE html>
<html<#if realm.internationalizationEnabled> lang="${locale.currentLanguageTag}" dir="${(locale.rtl)?then('rtl','ltr')}"</#if>>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="robots" content="noindex, nofollow">
    <title>${msg("loginTitle",(realm.displayName!''))}</title>
    <link rel="icon" type="image/svg+xml" href="${url.resourcesPath}/img/favicon.svg">
    <link rel="preload" as="image" href="${url.resourcesPath}/img/background.jpg">
    <link href="${url.resourcesPath}/css/fallback.css" rel="stylesheet">
    <link href="${url.resourcesPath}/dist/login.css" rel="stylesheet">
    <#if scripts??>
        <#list scripts as script>
            <script src="${script}" type="text/javascript"></script>
        </#list>
    </#if>
    <script type="importmap">
        { "imports": { "rfc4648": "${url.resourcesCommonPath}/vendor/rfc4648/rfc4648.js" } }
    </script>
    <script type="module" src="${url.resourcesPath}/js/passwordVisibility.js"></script>
    <script type="module">
        import { startSessionPolling } from "${url.resourcesPath}/js/authChecker.js";
        startSessionPolling("${url.ssoLoginInOtherTabsUrl?no_esc}");
    </script>
    <script type="module" src="${url.resourcesPath}/dist/login.js"></script>
</head>
<body>
<div id="kc-app" data-app-name="${realm.displayName!'Lens'}" data-background="${url.resourcesPath}/img/background.jpg">
  <div class="lens-fallback">
    <div class="lens-fallback-card">
      <p class="lens-fallback-brand">${realm.displayName!'Lens'}</p>
      <h1 id="kc-part-title"><#nested "header"></h1>

      <#if auth?has_content && auth.showUsername() && !auth.showResetCredentials()>
        <div id="kc-part-username" data-username="${auth.attemptedUsername}"
             data-restart-url="${url.loginRestartFlowUrl}" data-restart-label="${msg('restartLoginTooltip')}">
          <#nested "show-username">
          ${auth.attemptedUsername} · <a href="${url.loginRestartFlowUrl}">${msg("restartLoginTooltip")}</a>
        </div>
      </#if>

      <#-- App-initiated actions should not see warnings about the need to complete the action during login. -->
      <#if displayMessage && message?has_content && (message.type != 'warning' || !isAppInitiatedAction??)>
        <div id="kc-part-message" data-type="${message.type}">${kcSanitize(message.summary)?no_esc}</div>
      </#if>

      <div id="kc-part-form"><#nested "form"></div>

      <#if auth?has_content && auth.showTryAnotherWayLink()>
        <div id="kc-part-try-another-way">
          <form id="kc-select-try-another-way-form" action="${url.loginAction}" method="post" novalidate="novalidate">
            <input type="hidden" name="tryAnotherWay" value="on"/>
            <a id="try-another-way" class="pf-v5-c-button pf-m-secondary"
               href="javascript:document.forms['kc-select-try-another-way-form'].requestSubmit()">${kcSanitize(msg("doTryAnotherWay"))?no_esc}</a>
          </form>
        </div>
      </#if>

      <#if displayInfo>
        <div id="kc-part-info"><#nested "info"></div>
      </#if>
      <div id="kc-part-social"><#nested "socialProviders"></div>
    </div>
  </div>
</div>
</body>
</html>
</#macro>
