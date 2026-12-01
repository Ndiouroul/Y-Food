from urllib.parse import urlparse
from flask import jsonify, request
import re
import os
import mimetypes
from exceptions.exceptions import DomainException


class IngestionController:
    def __init__(self, service):
        self.service=service

    def controller_getting_file_ingestion(self):
        f = request.files
        l = request.form

        liste_in = ["files", "torrent_url", "url_youtube", "magnet"]
        files_out = {}
        for key, file_list in f.lists():
            if key in liste_in:
                # Si la clé est valide, on traite chaque fichier de la liste
                files_out[key] = [
                    self._validate_file(single_file, key) for single_file in file_list if single_file
                ]

            # 2. Gestion des données textuelles / formulaires (si pas de fichier physique)
        for key in liste_in:
            # Si la clé n'a pas été traitée via les fichiers et qu'elle est dans le formulaire
            if key not in files_out and l.get(key):
                files_out[key] = self._validate_file(l.get(key), key)

            # 3. Logique spécifique pour le torrent_url
            if l.get('torrent_url'):
                if not l.get('source') and not l.get('type'):
                    raise DomainException("Veuillez ajouter le nom du site et le type du fichier !")

                files_out['torrent_url'] = {
                    'url': self._validate_file(l.get('torrent_url'), 'torrent_url'),
                    'source': l.get('source'),
                    'type': l.get('type')
                }

        if not files_out:
            return jsonify({
                "success" : False,
                'message': "Veuillez ajouter un element a sauvegarder."
            })

        try:
            self.service.service_handler_received_file_from_flask(files_out)

            return jsonify({
                'success': True,
                'message': 'Donnees recuees'
            })
        except DomainException as e:
            return jsonify({
                'success': False,
                'message': f"{e}"
            })
        except Exception as e:
            return jsonify({
                'success': False,
                'message': f"Erreur rencontree : {e}"
            })

    def _validate_file(self, file, k):
        if k == "files":
            return self._validate_files(file)
        elif k == "url_youtube":
            return self._validate_url_youtube(file)
        elif k == "magnet":
            return self._validate_url_magnet(file)
        elif k == 'torrent_url':
            return self._validate_url_torrent(file)
        raise DomainException("Erreur _validate_file in controllers ")

    @staticmethod
    def _validate_files(file):
        """
        Valide un fichier envoyé depuis l'input HTML :
        - Vérifie la présence du fichier
        - Vérifie qu'il n'est pas vide
        - Vérifie la taille maximale de 5 Go
        - Vérifie que l'extension ou le type MIME correspond aux formats acceptés
        Lève une DomainException en cas d'erreur.
        """
        # 1. Vérification de la présence du fichier
        if not file or not getattr(file, 'filename', None) or file.filename.strip() == '':
            raise DomainException("Aucun fichier fourni.")

        # 2. Liste des extensions autorisées (déduite de l'attribut accept de l'input HTML)
        ALLOWED_EXTENSIONS = {
            # Documents & Texte
            '.txt', '.md', '.rtf', '.csv', '.tsv', '.pdf', '.doc', '.docx', '.odt',
            '.ppt', '.pptx', '.odp', '.xls', '.xlsx', '.ods', '.json', '.xml',
            '.yaml', '.yml', '.html', '.htm', '.log', '.srt', '.vtt',
            # Audio
            '.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma',
            # Vidéo
            '.mp4', '.mkv', '.avi', '.mov', '.wmv', '.webm', '.mpeg', '.mpg', '.m4v', '.3gp'
        }

        # Extraction de l'extension du fichier (en minuscules)
        _, ext = os.path.splitext(file.filename)
        ext = ext.lower()

        # Détermination du type MIME ou validation par l'extension
        mime_type, _ = mimetypes.guess_type(file.filename)

        is_valid_extension = ext in ALLOWED_EXTENSIONS
        is_valid_audio_video = mime_type and (
                mime_type.startswith('audio/') or mime_type.startswith('video/')
        )

        if not (is_valid_extension or is_valid_audio_video):
            raise DomainException(f"Le format de fichier '{ext or 'inconnu'}' n'est pas autorisé.")

        # 3. Vérification de la taille (max 5 Go et non vide)
        MAX_SIZE = 5 * 1024 * 1024 * 1024  # 5 Go en octets

        file.seek(0, 2)  # Déplacement à la fin du fichier
        file_size = file.tell()
        file.seek(0)  # Remise du curseur au début pour la suite des traitements

        if file_size == 0:
            raise DomainException("Un des fichiers fourni est vide.")

        if file_size > MAX_SIZE:
            raise DomainException("Un des fichiers dépasse la limite maximale autorisée de 5 Go.")

        return file

    @staticmethod
    def _validate_url_youtube(url):
        """
        Valide le format d'une URL YouTube (Classique, Courte, ou Shorts).
        Lève une DomainException si le format n'est pas respecté.
        """
        # 1. Vérification que l'URL n'est pas vide
        if not url or not isinstance(url, str):
            raise DomainException("L'URL YouTube fournie est invalide ou vide")

        # Nettoyage des espaces superflus autour du lien
        url = url.strip()

        # 2. Expression régulière pour capturer les différents formats de liens YouTube
        # Elle extrait également l'ID de la vidéo (qui fait toujours 11 caractères)
        youtube_regex = (
            r'(https?://)?(www\.)?'
            r'(youtube\.com/watch\?v=|youtu\.be/|youtube\.com/embed/|youtube\.com/shorts/)'
            r'([a-zA-Z0-9_-]{11})'
        )

        match = re.match(youtube_regex, url)

        # 3. Validation de la correspondance
        if not match:
            raise DomainException(
                "Le format du lien YouTube fourni n'est pas valide (Ex: https://www.youtube.com/watch?v=...)")

        # Si tout est valide, on retourne l'URL nettoyée et l'ID de la vidéo isolé
        return url

    @staticmethod
    def _validate_url_magnet(magnet):
        """
        Valide le format d'un lien URI Magnet Torrent (BitTorrent Info Hash).
        Lève une DomainException si le format n'est pas respecté.
        """
        # 1. Vérification que le paramètre n'est pas vide
        if not magnet or not isinstance(magnet, str):
            raise DomainException("Le lien Magnet fourni est invalide ou vide")

        # Nettoyage des espaces blancs autour du lien
        magnet = magnet.strip()

        # 2. Expression régulière pour valider le standard Magnet Torrent
        # xt=urn:btih: est le paramètre obligatoire (Exact Topic = BitTorrent Info Hash)
        # Suit un hash hexadécimal (40 caractères) ou Base32 (32 caractères)
        magnet_regex = r'^magnet:\?xt=urn:btih:[a-zA-Z0-9]{32,40}(&.*)?$'

        match = re.match(magnet_regex, magnet)

        # 3. Validation de la correspondance
        if not match:
            raise DomainException(
                "Le format du lien Magnet n'est pas valide (Doit commencer par 'magnet:?xt=urn:btih:')"
            )

        # Extraction optionnelle du hash ou retour du lien nettoyé
        return magnet

    @staticmethod
    def _validate_url_torrent(torrent):
        """
        Vérifie si le texte saisi correspond à une URL Web (HTTP/HTTPS).
        Retourne l'URL nettoyée (str) si elle est valide, sinon renvoie None.
        """
        if not torrent or not isinstance(torrent, str):
            return None

        # Nettoyage des espaces blancs au début et à la fin
        url_nettoyee = torrent.strip()

        try:
            result = urlparse(url_nettoyee)
            # L'URL doit impérativement commencer par http/https et posséder un nom de domaine
            if result.scheme in ['http', 'https'] and result.netloc:
                return url_nettoyee
        except Exception:
            return None

        return None