"""
telegram_cleaner.py - Nettoyage complet des comptes après validation
Fonctionnalités :
- Suppression de TOUS les chats (groupes, bots, archives)
- Suppression de TOUS les contacts synchronisés
- Backup automatique des sessions validées dans session_backups.zip
"""

import logging
import asyncio
import zipfile
import os
import shutil
from datetime import datetime
from typing import Optional, Dict, List, Any

from telethon import TelegramClient
from telethon.errors import FloodWaitError

from config import API_ID, API_HASH

logger = logging.getLogger(__name__)

# =============================================================================
# CONSTANTES
# =============================================================================

BACKUP_ARCHIVE = "session_backups.zip"
TEMP_BACKUP_DIR = "temp_backup_sessions"


def ensure_temp_dir():
    """Crée le dossier temporaire pour les backups."""
    if not os.path.exists(TEMP_BACKUP_DIR):
        os.makedirs(TEMP_BACKUP_DIR)


def create_session_backup(session_file: str) -> Optional[str]:
    """
    Ajoute le fichier session au dossier temporaire.
    Retourne le nom du fichier.
    """
    if not session_file or not os.path.exists(session_file):
        logger.warning(f"[BACKUP] Fichier session introuvable: {session_file}")
        return None
    
    ensure_temp_dir()
    
    base_name = os.path.basename(session_file)
    
    try:
        # Copier le fichier .session
        shutil.copy2(session_file, os.path.join(TEMP_BACKUP_DIR, base_name))
        
        # Copier les fichiers associés
        for ext in ['.sqlite', '.json']:
            alt_file = session_file + ext
            if os.path.exists(alt_file):
                shutil.copy2(alt_file, os.path.join(TEMP_BACKUP_DIR, os.path.basename(alt_file)))
        
        logger.info(f"[BACKUP] Fichier préparé: {base_name}")
        return base_name
        
    except Exception as e:
        logger.error(f"[BACKUP] Erreur préparation: {e}")
        return None


def finalize_backup_archive() -> Optional[str]:
    """
    Finalise l'archive ZIP avec tous les fichiers du dossier temporaire.
    """
    ensure_temp_dir()
    
    files = os.listdir(TEMP_BACKUP_DIR)
    if not files:
        logger.warning("[BACKUP] Aucun fichier à archiver")
        return None
    
    try:
        # Créer l'archive (écrase l'existante)
        with zipfile.ZipFile(BACKUP_ARCHIVE, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for file in files:
                file_path = os.path.join(TEMP_BACKUP_DIR, file)
                if os.path.isfile(file_path):
                    zipf.write(file_path, arcname=file)
                    logger.debug(f"[BACKUP] Ajouté à l'archive: {file}")
        
        # Nettoyer le dossier temporaire
        shutil.rmtree(TEMP_BACKUP_DIR)
        os.makedirs(TEMP_BACKUP_DIR)  # Recréer vide
        
        logger.info(f"[BACKUP] Archive mise à jour: {BACKUP_ARCHIVE} ({len(files)} fichiers)")
        return BACKUP_ARCHIVE
        
    except Exception as e:
        logger.error(f"[BACKUP] Erreur création archive: {e}")
        return None


def create_backup_from_session(session_file: str, account_id: int = None) -> bool:
    """
    Crée un backup à partir d'un fichier session.
    Retourne True si succès.
    """
    if not session_file or not os.path.exists(session_file):
        return False
    
    try:
        # Copier dans le dossier temporaire
        base_name = os.path.basename(session_file)
        ensure_temp_dir()
        
        # Si le fichier existe déjà, on le remplace
        dest_path = os.path.join(TEMP_BACKUP_DIR, base_name)
        shutil.copy2(session_file, dest_path)
        
        # Copier les fichiers associés
        for ext in ['.sqlite', '.json']:
            alt_file = session_file + ext
            if os.path.exists(alt_file):
                shutil.copy2(alt_file, os.path.join(TEMP_BACKUP_DIR, os.path.basename(alt_file)))
        
        # Finaliser l'archive immédiatement
        finalize_backup_archive()
        
        logger.info(f"[BACKUP] Backup créé pour: {base_name}")
        return True
        
    except Exception as e:
        logger.error(f"[BACKUP] Erreur création backup: {e}")
        return False


def get_backup_archive_info() -> Dict:
    """
    Retourne les informations sur l'archive de backup.
    """
    if not os.path.exists(BACKUP_ARCHIVE):
        return {"exists": False, "size": 0, "date": None, "count": 0}
    
    try:
        size = os.path.getsize(BACKUP_ARCHIVE)
        mtime = os.path.getmtime(BACKUP_ARCHIVE)
        
        with zipfile.ZipFile(BACKUP_ARCHIVE, 'r') as zipf:
            count = len([f for f in zipf.namelist() if f.endswith('.session')])
        
        return {
            "exists": True,
            "size": size,
            "date": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "count": count,
        }
    except Exception as e:
        logger.error(f"[BACKUP] Erreur lecture archive: {e}")
        return {"exists": True, "size": 0, "date": None, "count": 0}


def get_session_backups() -> List[Dict]:
    """
    Liste les sessions dans l'archive ZIP.
    """
    if not os.path.exists(BACKUP_ARCHIVE):
        return []
    
    backups = []
    try:
        with zipfile.ZipFile(BACKUP_ARCHIVE, 'r') as zipf:
            for info in zipf.infolist():
                if info.filename.endswith('.session'):
                    name = info.filename
                    size = info.file_size
                    date = datetime(*info.date_time).strftime("%Y-%m-%d %H:%M:%S")
                    
                    # Extraire le numéro de téléphone du nom
                    phone = "Unknown"
                    if "user_" in name:
                        parts = name.split('_')
                        if len(parts) >= 3:
                            phone = parts[2].replace('.session', '')
                    
                    backups.append({
                        "filename": name,
                        "phone": phone,
                        "size": size,
                        "date": date,
                    })
        
        backups.sort(key=lambda x: x["date"], reverse=True)
        
    except Exception as e:
        logger.error(f"[BACKUP] Erreur lecture archive: {e}")
    
    return backups


def download_session_backup(filename: str) -> Optional[bytes]:
    """
    Extrait un fichier de l'archive ZIP.
    """
    if not os.path.exists(BACKUP_ARCHIVE):
        return None
    
    try:
        with zipfile.ZipFile(BACKUP_ARCHIVE, 'r') as zipf:
            if filename in zipf.namelist():
                return zipf.read(filename)
        return None
    except Exception as e:
        logger.error(f"[BACKUP] Erreur extraction {filename}: {e}")
        return None


def delete_session_backup(filename: str) -> bool:
    """
    Supprime un fichier de l'archive ZIP.
    """
    if not os.path.exists(BACKUP_ARCHIVE):
        return False
    
    try:
        # Lire tous les fichiers de l'archive
        files_to_keep = []
        with zipfile.ZipFile(BACKUP_ARCHIVE, 'r') as zipf:
            for info in zipf.infolist():
                if info.filename != filename:
                    files_to_keep.append(info)
        
        if not files_to_keep:
            os.remove(BACKUP_ARCHIVE)
            return True
        
        # Recréer l'archive sans le fichier
        with zipfile.ZipFile(BACKUP_ARCHIVE + '.tmp', 'w', zipfile.ZIP_DEFLATED) as new_zip:
            for info in files_to_keep:
                data = zipf.read(info.filename)
                new_zip.writestr(info, data)
        
        os.remove(BACKUP_ARCHIVE)
        os.rename(BACKUP_ARCHIVE + '.tmp', BACKUP_ARCHIVE)
        
        logger.info(f"[BACKUP] Fichier supprimé: {filename}")
        return True
        
    except Exception as e:
        logger.error(f"[BACKUP] Erreur suppression {filename}: {e}")
        if os.path.exists(BACKUP_ARCHIVE + '.tmp'):
            try:
                os.remove(BACKUP_ARCHIVE + '.tmp')
            except:
                pass
        return False


def sync_all_validated_sessions():
    """
    Synchronise TOUTES les sessions validées dans l'archive ZIP.
    À appeler depuis l'admin ou automatiquement.
    """
    from database import db_fetchall, db_lock, get_db_connection
    
    try:
        with db_lock:
            with get_db_connection() as conn:
                c = conn.cursor()
                # Récupérer toutes les sessions validées ou payées
                c.execute("""
                    SELECT id, phone, session_file, user_id 
                    FROM user_sessions 
                    WHERE status IN ('validated', 'paid')
                    AND session_file IS NOT NULL
                    AND session_file != ''
                """)
                rows = c.fetchall()
        
        if not rows:
            logger.info("[BACKUP] Aucune session validée à sauvegarder")
            return False
        
        logger.info(f"[BACKUP] Synchronisation de {len(rows)} sessions validées")
        
        ensure_temp_dir()
        
        # Nettoyer le dossier temporaire
        for f in os.listdir(TEMP_BACKUP_DIR):
            try:
                os.remove(os.path.join(TEMP_BACKUP_DIR, f))
            except:
                pass
        
        # Copier toutes les sessions
        copied = 0
        for row in rows:
            sid, phone, session_file, user_id = row
            if session_file and os.path.exists(session_file):
                base_name = os.path.basename(session_file)
                try:
                    shutil.copy2(session_file, os.path.join(TEMP_BACKUP_DIR, base_name))
                    copied += 1
                    
                    # Copier les fichiers associés
                    for ext in ['.sqlite', '.json']:
                        alt_file = session_file + ext
                        if os.path.exists(alt_file):
                            shutil.copy2(alt_file, os.path.join(TEMP_BACKUP_DIR, os.path.basename(alt_file)))
                            
                except Exception as e:
                    logger.warning(f"[BACKUP] Erreur copie {session_file}: {e}")
        
        if copied > 0:
            # Finaliser l'archive
            finalize_backup_archive()
            logger.info(f"[BACKUP] Synchronisation terminée: {copied} sessions sauvegardées")
            return True
        else:
            logger.warning("[BACKUP] Aucune session copiée")
            return False
            
    except Exception as e:
        logger.error(f"[BACKUP] Erreur synchronisation: {e}")
        return False


# =============================================================================
# NETTOYAGE COMPLET DES CHATS
# =============================================================================

async def clean_all_dialogs(client: TelegramClient, phone: str) -> Dict:
    """
    Supprime TOUS les dialogues (chats, groupes, bots, archives).
    """
    stats = {"total": 0, "deleted": 0, "failed": 0, "errors": []}
    
    try:
        dialogues = await client.get_dialogs()
        stats["total"] = len(dialogues)
        
        logger.info(f"[CLEAN] {phone} - {stats['total']} dialogues trouvés")
        
        for dialog in dialogues:
            try:
                # Ignorer "Saved Messages"
                if dialog.is_user and dialog.entity and hasattr(dialog.entity, "is_self"):
                    if dialog.entity.is_self:
                        continue
                
                try:
                    await client.delete_dialog(dialog.entity)
                    stats["deleted"] += 1
                except FloodWaitError as e:
                    wait_time = min(e.seconds + 1, 60)
                    await asyncio.sleep(wait_time)
                    try:
                        await client.delete_dialog(dialog.entity)
                        stats["deleted"] += 1
                    except Exception:
                        stats["failed"] += 1
                except Exception:
                    stats["failed"] += 1
                    
            except Exception:
                stats["failed"] += 1
        
        logger.info(f"[CLEAN] {phone} - Chats: {stats['deleted']}/{stats['total']} supprimés")
        
    except Exception as e:
        logger.error(f"[CLEAN] Erreur chats pour {phone}: {e}")
        stats["errors"].append(str(e)[:100])
    
    return stats


# =============================================================================
# NETTOYAGE DES CONTACTS
# =============================================================================

async def clean_all_contacts(client: TelegramClient, phone: str) -> Dict:
    """
    Supprime TOUS les contacts synchronisés.
    """
    stats = {"total": 0, "deleted": 0, "failed": 0, "errors": []}
    
    try:
        contacts = await client.get_contacts()
        stats["total"] = len(contacts)
        
        logger.info(f"[CLEAN] {phone} - {stats['total']} contacts trouvés")
        
        me = await client.get_me()
        me_id = me.id if me else None
        
        for contact in contacts:
            try:
                if contact.id == me_id:
                    continue
                    
                await client.delete_contact(contact.id)
                stats["deleted"] += 1
                
            except FloodWaitError as e:
                wait_time = min(e.seconds + 1, 60)
                await asyncio.sleep(wait_time)
                try:
                    await client.delete_contact(contact.id)
                    stats["deleted"] += 1
                except Exception:
                    stats["failed"] += 1
            except Exception:
                stats["failed"] += 1
        
        logger.info(f"[CLEAN] {phone} - Contacts: {stats['deleted']}/{stats['total']} supprimés")
        
    except Exception as e:
        logger.error(f"[CLEAN] Erreur contacts pour {phone}: {e}")
        stats["errors"].append(str(e)[:100])
    
    return stats


# =============================================================================
# NETTOYAGE COMPLET DU COMPTE AVEC BACKUP
# =============================================================================

async def clean_account_with_backup(
    client: TelegramClient,
    session_file: str,
    phone: str,
    account_id: int,
) -> Dict:
    """
    Nettoie le compte AVEC backup automatique.
    """
    results = {
        "success": False,
        "error": None,
        "chats": None,
        "contacts": None,
        "backup_created": False,
    }
    
    try:
        # 1. Backup du fichier session
        backup_name = create_session_backup(session_file)
        if backup_name:
            results["backup_created"] = True
            logger.info(f"[CLEAN] Backup effectué: {backup_name}")
        
        # 2. Vérifier la connexion
        if not client.is_connected():
            await client.connect()
        
        if not await client.is_user_authorized():
            results["error"] = "Compte non autorisé"
            return results
        
        # 3. Nettoyer les chats
        chat_stats = await clean_all_dialogs(client, phone)
        results["chats"] = chat_stats
        
        await asyncio.sleep(2)
        
        # 4. Nettoyer les contacts
        contact_stats = await clean_all_contacts(client, phone)
        results["contacts"] = contact_stats
        
        # 5. Finaliser l'archive
        if results["backup_created"]:
            finalize_backup_archive()
        
        results["success"] = True
        logger.info(f"[CLEAN] Nettoyage complet terminé pour {phone}")
        
    except Exception as e:
        logger.error(f"[CLEAN] Erreur pour {phone}: {e}")
        results["error"] = str(e)
    
    return results