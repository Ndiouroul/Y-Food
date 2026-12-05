import {notifManager} from "./components/features/features.js"

(function($) {
    $(document).ready(function() {
        $(document).on('submit', '#form-signup-complete', function(event) {
            event.preventDefault();
            const loader = $('#bloc-loader-signup-complete #loader');
            const alerte = $('#alerte-signup-complete');
            const formData = new FormData(this);

            loader.removeClass('hidden');
            alerte.addClass('hidden').removeClass('is-success is-error')
                  .removeClass('text-green-700 shadow-green-700 bg-green-200 text-red-700 shadow-md shadow-red-700 bg-red-200')
                  .text('');

            $.ajax({
                type: 'POST',
                url: '/inscription/completer/submit',
                data: formData,
                processData: false,
                contentType: false,
                dataType: 'json',
                headers: { "X-CSRFToken": $('meta[name="csrf-token"]').attr('content') },
                success: function(response) {
                    loader.addClass('hidden');
                    alerte.removeClass('hidden').text(response.message);
                    if (response.success) {
                        notifManager(response.message, true);
                        alerte.addClass('is-success');
                        setTimeout(function () { window.location.href = '/login'; }, 1800);
                    } else {
                        alerte.addClass('is-error');
                    }
                },
                error: function(xhr) {
                    loader.addClass('hidden');
                    alerte.removeClass('hidden').addClass('is-error')
                        .text('Erreur ' + xhr.status + ': ' + (xhr.statusText || 'Une erreur est survenue'));
                }
            });
        });

        $('#spwd').change(function() {
            const type = $(this).is(':checked') ? 'text' : 'password';
            $('#pwd1').attr('type', type);
            $('#pwd2').attr('type', type);
        });
    });
})(jQuery);
