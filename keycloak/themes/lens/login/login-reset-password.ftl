<#-- Forgot password (pages/ResetPasswordPage.vue); the plain form is for browsers without JavaScript. -->
<#import "template.ftl" as layout>
<@layout.registrationLayout displayInfo=true displayMessage=!messagesPerField.existsError('username'); section>
    <#if section = "header">
        ${msg("emailForgotTitle")}
    <#elseif section = "form">
        <#assign usernameLabel><#if !realm.loginWithEmailAllowed>${msg("username")}<#elseif !realm.registrationEmailAsUsername>${msg("usernameOrEmail")}<#else>${msg("email")}</#if></#assign>
        <#assign instruction><#if realm.duplicateEmailsAllowed>${msg("emailInstructionUsername")}<#else>${msg("emailInstruction")}</#if></#assign>
        <div data-lens-page="reset-password"
             data-action="${url.loginAction}"
             data-username="${auth.attemptedUsername!''}"
             data-username-label="${usernameLabel}"
             data-instruction="${instruction}"
             data-submit-label="${msg('doSubmit')}"
             data-back-url="${url.loginUrl}"
             data-back-label="${msg('backToLogin')}"
             data-error="${messagesPerField.get('username')}"></div>
        <form id="kc-reset-password-form" class="lens-native" action="${url.loginAction}" method="post">
            <label for="username">${usernameLabel}</label>
            <input id="username" name="username" value="${auth.attemptedUsername!''}" type="text" autofocus>
            <#if messagesPerField.existsError('username')>
                <p class="kc-feedback-text">${kcSanitize(messagesPerField.get('username'))?no_esc}</p>
            </#if>
            <input type="submit" value="${msg('doSubmit')}">
            <a href="${url.loginUrl}">${msg("backToLogin")}</a>
        </form>
    <#elseif section = "info">
        <#if realm.duplicateEmailsAllowed>${msg("emailInstructionUsername")}<#else>${msg("emailInstruction")}</#if>
    </#if>
</@layout.registrationLayout>
