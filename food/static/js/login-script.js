import {notifManager} from "./components/features/features.js"

(function($) {
    $(document).ready(function() {
    function resetAlert(alerte) {
        alerte.addClass('hidden').removeClass('is-success is-error')
              .removeClass('text-green-700 shadow-green-700 bg-green-200 text-red-700 shadow-md shadow-red-700 bg-red-200')
              .text('');
    }

    function envoyerFormulaire(formId, route, methode, loader, alerte) {
        let formData = new FormData($('#' + formId)[0]);

        if (loader) loader.removeClass('hidden')
        resetAlert(alerte);

        $.ajax({
            type: methode,
            url: route,
            data: formData,
            processData: false,
            contentType: false,
            dataType: 'json',
            headers: {
            "X-CSRFToken": $('meta[name="csrf-token"]').attr('content')
            },

            success: function(response) {
                loader.addClass('hidden');
                alerte.removeClass('hidden').text(response.message);
                if (response.success) {
                    notifManager(response.message, true)
                    alerte.addClass('is-success');
                    setTimeout(function () { window.location.href = "dashboard" }, 1200)
                } else {
                    alerte.addClass('is-error');
                }
            },
            error: function(xhr) {
                loader.addClass('hidden');
                alerte.removeClass('hidden').addClass('is-error')
                      .text("Erreur " + xhr.status + ": " + (xhr.statusText || "Une erreur est survenue"));
                console.log(xhr.responseText);
            }
        });
    }

    $(document).on('submit', '#form-login', function(event) {
        event.preventDefault();
        sessionStorage.clear()
        envoyerFormulaire('form-login', '/connexion/submit', "POST", $('#form-login #bloc-loader-login #loader'), $('#form-login #alerte-login'));
    });

});
})(jQuery);

$('#spwd').change(function() {
    if ($(this).is(':checked')) {
        $('#pwd').attr('type', 'text');
    } else {
        $('#pwd').attr('type', 'password');
    }
});
