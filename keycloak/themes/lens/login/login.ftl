<#--
  Sign in. The data-* attributes are what the Vue app needs (pages/LoginPage.vue); the plain form
  under it is for browsers without JavaScript.
-->
<#import "template.ftl" as layout>
<@layout.registrationLayout displayMessage=!messagesPerField.existsError('username','password') displayInfo=realm.password && realm.registrationAllowed && !registrationDisabled??; section>
    <#if section = "header">
        ${msg("loginAccountTitle")}
    <#elseif section = "form">
        <#if realm.password>
        <#assign usernameLabel><#if !realm.loginWithEmailAllowed>${msg("username")}<#elseif !realm.registrationEmailAsUsername>${msg("usernameOrEmail")}<#else>${msg("email")}</#if></#assign>
        <div data-lens-page="login"
             data-action="${url.loginAction}"
             data-username="${login.username!''}"
             data-username-label="${usernameLabel}"
             data-username-hidden="${(usernameHidden??)?c}"
             data-password-label="${msg('password')}"
             data-show-password="${msg('showPassword')}"
             data-hide-password="${msg('hidePassword')}"
             data-remember-me="${(realm.rememberMe && !usernameHidden??)?c}"
             data-remember-me-checked="${(login.rememberMe??)?c}"
             data-remember-me-label="${msg('rememberMe')}"
             <#if realm.resetPasswordAllowed>data-forgot-url="${url.loginResetCredentialsUrl}" data-forgot-label="${msg('doForgotPassword')}"</#if>
             <#if realm.registrationAllowed && !registrationDisabled??>data-register-url="${url.registrationUrl}" data-register-label="${msg('doRegister')}" data-no-account-label="${msg('noAccount')}"</#if>
             data-credential-id="${auth.selectedCredential!''}"
             data-submit-label="${msg('doLogIn')}"
             data-error="${messagesPerField.getFirstError('username','password')}"></div>
        <form id="kc-form-login" class="lens-native" action="${url.loginAction}" method="post">
            <#if !usernameHidden??>
                <label for="username">${usernameLabel}</label>
                <input id="username" name="username" value="${login.username!''}" type="text" autocomplete="username" autofocus>
            </#if>
            <label for="password">${msg("password")}</label>
            <input id="password" name="password" type="password" autocomplete="current-password">
            <#if messagesPerField.existsError('username','password')>
                <p class="kc-feedback-text">${kcSanitize(messagesPerField.getFirstError('username','password'))?no_esc}</p>
            </#if>
            <#if realm.rememberMe && !usernameHidden??>
                <label><input type="checkbox" name="rememberMe" <#if login.rememberMe??>checked</#if>> ${msg("rememberMe")}</label>
            </#if>
            <input type="hidden" name="credentialId" value="${auth.selectedCredential!''}">
            <input type="submit" name="login" value="${msg('doLogIn')}">
            <#if realm.resetPasswordAllowed>
                <a href="${url.loginResetCredentialsUrl}">${msg("doForgotPassword")}</a>
            </#if>
        </form>
        </#if>
    <#elseif section = "info">
        <#if realm.password && realm.registrationAllowed && !registrationDisabled??>
            <span>${msg("noAccount")} <a href="${url.registrationUrl}">${msg("doRegister")}</a></span>
        </#if>
    <#elseif section = "socialProviders">
        <#if realm.password && social.providers?? && social.providers?has_content>
            <ul class="lens-social">
                <#list social.providers as p>
                    <li><a id="social-${p.alias}" class="pf-v5-c-button pf-m-secondary" href="${p.loginUrl}">${p.displayName!}</a></li>
                </#list>
            </ul>
        </#if>
    </#if>
</@layout.registrationLayout>
