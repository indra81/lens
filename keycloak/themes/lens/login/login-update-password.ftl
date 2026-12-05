<#-- Choose a new password (pages/UpdatePasswordPage.vue); the plain form is for browsers without JavaScript. -->
<#import "template.ftl" as layout>
<@layout.registrationLayout displayMessage=!messagesPerField.existsError('password','password-confirm'); section>
    <#if section = "header">
        ${msg("updatePasswordTitle")}
    <#elseif section = "form">
        <div data-lens-page="update-password"
             data-action="${url.loginAction}"
             data-new-label="${msg('passwordNew')}"
             data-confirm-label="${msg('passwordConfirm')}"
             data-show-password="${msg('showPassword')}"
             data-hide-password="${msg('hidePassword')}"
             data-logout-label="${msg('logoutOtherSessions')}"
             data-submit-label="${msg('doSubmit')}"
             <#if isAppInitiatedAction??>data-cancel-label="${msg('doCancel')}"</#if>
             data-error-new="${messagesPerField.get('password')}"
             data-error-confirm="${messagesPerField.get('password-confirm')}"></div>
        <form id="kc-passwd-update-form" class="lens-native" action="${url.loginAction}" method="post">
            <label for="password-new">${msg("passwordNew")}</label>
            <input id="password-new" name="password-new" type="password" autocomplete="new-password" autofocus>
            <#if messagesPerField.existsError('password')><p class="kc-feedback-text">${kcSanitize(messagesPerField.get('password'))?no_esc}</p></#if>
            <label for="password-confirm">${msg("passwordConfirm")}</label>
            <input id="password-confirm" name="password-confirm" type="password" autocomplete="new-password">
            <#if messagesPerField.existsError('password-confirm')><p class="kc-feedback-text">${kcSanitize(messagesPerField.get('password-confirm'))?no_esc}</p></#if>
            <label><input type="checkbox" name="logout-sessions" checked> ${msg("logoutOtherSessions")}</label>
            <input type="submit" value="${msg('doSubmit')}">
            <#if isAppInitiatedAction??><input type="submit" name="cancel-aia" value="${msg('doCancel')}"></#if>
        </form>
    </#if>
</@layout.registrationLayout>
