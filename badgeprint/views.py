from django.shortcuts import render, redirect, Http404
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse, FileResponse
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.contrib.auth import authenticate, login, logout
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from rest_framework import viewsets, status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from .models import Community, Event, Printer, PrinterUser, Participant, Service
from .lib.labelprint import print_text, send_raster_file_to_printer
from .lib.brotherql import BrotherQLPrinter
from .serializers import ParticipantSerializer, PrinterSerializer
import json, os, requests, uuid, time
import csv
import io
import re
import zipfile


def _get_user_printer(user, ticket_type=None):
    printer_user = None
    if ticket_type:
        printer_user = PrinterUser.objects.filter(user=user, ticket_type=ticket_type).first()
    if not printer_user:
        printer_user = PrinterUser.objects.filter(user=user).first()
    return printer_user.printer if printer_user else None


def _is_truthy(value):
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 'on')


def _media_artifact_paths(code, label):
    media_url_prefix = str(settings.MEDIA_URL).strip('/')
    png_file_path = f"{settings.MEDIA_ROOT}/badgeprint/labels/{code}-{label}.png"
    raster_file_path = f"{settings.MEDIA_ROOT}/badgeprint/labels/{code}-{label}.raster"
    png_url = f"/{media_url_prefix}/badgeprint/labels/{code}-{label}.png"
    raster_url = f"/{media_url_prefix}/badgeprint/labels/{code}-{label}.raster"
    return {
        'png_file_path': png_file_path,
        'raster_file_path': raster_file_path,
        'png_url': png_url,
        'raster_url': raster_url,
    }


def _resolve_participant_by_identifier(code_or_id):
    try:
        participant = Participant.objects.get(code=code_or_id)
        return participant
    except Participant.DoesNotExist:
        pass

    try:
        return Participant.objects.get(id=code_or_id)
    except (Participant.DoesNotExist, ValueError, ValidationError):
        return None


def _select_cached_printer(printers, event_id=None):
    if not printers:
        return None

    if event_id:
        event_id = str(event_id)
        event_printers = [p for p in printers if str(p.get('event') or '') == event_id]
        if event_printers:
            return event_printers[0]

    shared_printers = [p for p in printers if not p.get('event')]
    if shared_printers:
        return shared_printers[0]

    return printers[0]


def _sanitize_filename(value):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value).strip())
    return cleaned or "participant"


def _participant_qr_payload(participant):
    return participant.code if participant.code else str(participant.id)


def _participant_qr_filename(participant, payload):
    human = f"{participant.first_name}_{participant.last_name}".strip("_")
    slug = _sanitize_filename(human if human else payload)
    return f"{slug}_{payload}.png"


def _generate_qr_png_bytes(payload, box_size=14, border=4):
    import qrcode

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    png_buffer = io.BytesIO()
    image.save(png_buffer, format='PNG')
    return png_buffer.getvalue()

def list_all_event(request):
    # List all events
    if request.user.is_authenticated:
        return HttpResponseRedirect(reverse('list_my_event'))
    else:
        context = {
            'json_api': 'json_list_public_event',
        }
        return render(request, 'badgeprint/front.html', context)
        # return HttpResponseRedirect(reverse('badgeprint_logon'))

def list_my_event(request):
    # List my events
    if request.user.is_authenticated:
        context = {
            'json_api': 'json_list_my_event',
        }
        return render(request, 'badgeprint/events.html', context)
    else:
        return HttpResponseRedirect(reverse('badgeprint_logon'))

def json_list_public_event(request):
    # return all public events in json
    item_list = Event.objects.filter(public=True, active=True).order_by('-start_time')
    total = item_list.count()
    json_items = {'total': total, 'data': []}
    for i in item_list:
        json_item = dict()
        json_item['id'] = i.id
        json_item['code'] = f"{i.platform}-{i.code}"
        json_item['name'] = i.name
        json_item['logo'] = f"{i.logo}"
        json_item['start_time'] = i.start_time
        json_items['data'].append(json_item)
    return JsonResponse(json_items)

def json_list_my_event(request):
    # return all events in json
    if request.user.is_authenticated:
        #communities_list = Community.objects.filter(admins__contains=1, active=True)
        # item_list = Event.objects.filter((Q(owner=request.user) | Q(community__in=communities_list)) & Q(active=True)).order_by('-start_time')
        item_list = Event.objects.filter((Q(owner=request.user)) & Q(active=True)).order_by('-start_time')
        total = item_list.count()
        json_items = {'total': total, 'data': []}
        for i in item_list:
            json_item = dict()
            json_item['id'] = i.id
            json_item['code'] = f"{i.platform}-{i.code}"
            json_item['name'] = i.name
            json_item['logo'] = f"{i.logo}"
            json_item['start_time'] = i.start_time
            json_items['data'].append(json_item)
        return JsonResponse(json_items)
    else:
        raise Http404("Authentication is required.")

def get_event(request, event_id):
    event = Event.objects.get(id=event_id)
    if request.user.is_authenticated:
        # List all participants from requested event.
        return render(request, 'badgeprint/participants.html', {'id': event_id,
                                                                'event_name': event.name,
                                                                'event_id': event.id})
    else:
        return render(request, 'badgeprint/event.html', {'id': event_id,
                                                        'event_name': event.name,
                                                        'event_id': event.id})


def download_event_qr_zip(request, event_id):
    if not request.user.is_authenticated:
        raise Http404("Authentication is required.")

    try:
        event = Event.objects.get(id=event_id)
    except Event.DoesNotExist:
        raise Http404("Event not found")

    participants = Participant.objects.filter(event=event).order_by('first_name', 'last_name', 'email', 'id')
    if not participants.exists():
        messages.warning(request, 'No participants found for this event.')
        return HttpResponseRedirect(reverse('get_my_event', kwargs={'event_id': event.id}))

    zip_buffer = io.BytesIO()
    manifest_buffer = io.StringIO()
    manifest_writer = csv.DictWriter(
        manifest_buffer,
        fieldnames=[
            'event_id',
            'event_code',
            'participant_id',
            'participant_code',
            'email',
            'status',
            'qr_payload',
            'file_name',
        ],
    )
    manifest_writer.writeheader()

    try:
        with zipfile.ZipFile(zip_buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for participant in participants:
                payload = _participant_qr_payload(participant)
                file_name = _participant_qr_filename(participant, payload)
                archive.writestr(file_name, _generate_qr_png_bytes(payload))
                manifest_writer.writerow({
                    'event_id': str(event.id),
                    'event_code': event.code or '',
                    'participant_id': str(participant.id),
                    'participant_code': participant.code or '',
                    'email': participant.email or '',
                    'status': participant.status,
                    'qr_payload': payload,
                    'file_name': file_name,
                })

            archive.writestr('manifest.csv', manifest_buffer.getvalue().encode('utf-8'))
    except ModuleNotFoundError:
        return JsonResponse({'status': "Missing dependency 'qrcode'. Install from requirements.txt"}, status=500)

    zip_buffer.seek(0)
    zip_name = f"participant_qr_{_sanitize_filename(event.code or event.id)}.zip"
    return FileResponse(zip_buffer, as_attachment=True, filename=zip_name)


def json_event_participant(request, event_id):
    # return all events in json
    if request.user.is_authenticated:
        item_list = Participant.objects.filter(event=event_id).order_by('first_name')
        total = item_list.count()
        attended = item_list.filter(status=Participant.STATUS_ATTENDED).count()
        json_items = {'total': total, 'attended': attended, 'data': []}
        for i in item_list:
            json_item = dict()
            json_item['id'] = i.id
            json_item['event'] = f"{i.event}"
            json_item['code'] = i.code
            json_item['ticket_type'] = i.ticket_type
            json_item['first_name'] = i.first_name
            json_item['last_name'] = i.last_name
            json_item['company'] = i.company
            json_item['phone'] = i.phone
            json_item['email'] = i.email
            json_item['status'] = i.status
            json_items['data'].append(json_item)
        return JsonResponse(json_items)
    else:
        raise Http404("Authentication is required.")


def json_event_stats(request, event_id):
    # return all events in json
    if request.user.is_authenticated:
        item_list = Participant.objects.filter(event=event_id).order_by('first_name')
        total = item_list.count()
        attended = item_list.filter(status=Participant.STATUS_ATTENDED).count()
        json_items = {'total': total, 'attended': attended}
        return JsonResponse(json_items)
    else:
        raise Http404("Authentication is required.")


def event_checkinreset(request, event_id):
    if request.user.is_authenticated:
        participant_list = Participant.objects.filter(event=event_id)
        for participant in participant_list:
            participant.status = Participant.STATUS_ATTENDING
            participant.save()
        return HttpResponseRedirect('/')
    else:
        raise Http404("Authentication is required.")


def print_participant_label(request, participant_id):
    if request.user.is_authenticated:
        # Retrieve participant information
        participant = Participant.objects.get(id=participant_id)
        # Additional: marking participant
        description = f'For {participant} in {participant.event}.'
        if participant.status != Participant.STATUS_ATTENDED:
            participant.status = Participant.STATUS_ATTENDED
            participant.save()
            metadata = {
                'event_id': participant.event.id,
                'participant_id': participant.id,
                'provider_id': request.user.id
            }
            service = Service(title='Event checkin', description=description, metadata=metadata)
            service.save()
        # Log badge print to Service
        metadata = {
            'event_id': participant.event.id,
            'participant_id': participant.id,
            'provider_id': request.user.id
        }
        service = Service(title='Badge print', description=description, metadata=metadata)
        service.save()
        # Print to label printer
        printer = _get_user_printer(request.user, participant.ticket_type)
        if not printer:
            messages.error(request, 'No printer configured for your account.')
            return HttpResponseRedirect(reverse('get_my_event', kwargs={'event_id': participant.event.id}))
        data = {
            'code': participant.code,
            'participant': participant,
            'printer': printer,
            'event_name': participant.event.name,
            'first_name': participant.first_name,
            'last_name': participant.last_name,
            'company': participant.company,
            'label_size': printer.label,
            'printer_uri': printer.uri,
            'printer_model': 'QL-720NW',
            'orientation': 'rotated',
            'logo': participant.event.logo,
            'label_tpl': participant.event.label_tpl if participant.event.label_tpl else '',
            'ticket_type': participant.ticket_type,
            'debug': printer.debug,
        }
        print_text(**data)
        # return to event participant list page
        return HttpResponseRedirect(reverse('get_my_event', kwargs={'event_id': participant.event.id}))
    else:
        raise Http404("Authentication is required.")


def print_participant_label_api(request, participant_id):
    # Retrieve participant information
    if len(participant_id) == 23:
        participant = Participant.objects.get(code=participant_id)
    else:
        participant = Participant.objects.get(id=participant_id)
    # Additional: marking participant
    description = f'For {participant} in {participant.event}.'
    if participant.status != Participant.STATUS_ATTENDED:
        participant.status = Participant.STATUS_ATTENDED
        participant.save()
        metadata = {
            'event_id': participant.event.id,
            'participant_id': participant.id,
            'provider_id': request.user.id
        }
        service = Service(title='Event checkin', description=description, metadata=metadata)
        service.save()
    # Log badge print to Service
    metadata = {
        'event_id': participant.event.id,
        'participant_id': participant.id,
        'provider_id': request.user.id
    }
    service = Service(title='Badge print', description=description, metadata=metadata)
    service.save()
    # Print to label printer
    default_user = User.objects.filter(id=1).first()
    if not default_user:
        return JsonResponse({'status': 'no default printer user configured'}, status=404)

    printer = _get_user_printer(default_user, participant.ticket_type)
    if not printer:
        return JsonResponse({'status': 'no printer mapping found'}, status=404)

    data = {
        'code': participant.code,
        'event_name': participant.event.name,
        'first_name': participant.first_name,
        'last_name': participant.last_name,
        'company': participant.company,
        'label_size': printer.label,
        'printer_uri': printer.uri,
        'printer_model': 'QL-720NW',
        'orientation': 'rotated',
        'logo': participant.event.logo,
        'label_tpl': participant.event.label_tpl,
        'ticket_type': participant.ticket_type,
        'debug': printer.debug,
    }
    print_text(**data)
    # return to list_event_participant page
    return HttpResponse()


def badgeprint_logon(request):
    if request.user.is_authenticated:
        return HttpResponseRedirect(reverse('list_all_event'))
    else:
        email = request.POST.get('inputEmail', '')
        password = request.POST.get('inputPassword', '')
        if email != '' and password != '':
            try:
                username = User.objects.get(email=email).username
            except ObjectDoesNotExist:
                return render(request, 'badgeprint/logon.html')
            user = authenticate(username=username, password=password)
            if user is not None:
                login(request, user)
            return HttpResponseRedirect(reverse('list_all_event'))
        else:
            return render(request, 'badgeprint/logon.html')


def badgeprint_logoff(request):
    if request.user.is_authenticated:
        logout(request)
    return HttpResponseRedirect(reverse('badgeprint_logon'))


def create_label(code, printer_override=None):
    participant = _resolve_participant_by_identifier(code)
    if not participant:
        return {'status': 'not found'}
    printer = printer_override
    if not printer:
        printer_reload = False
        printers = cache.get('badgeprint_printers')
        if not printers:
            printer_reload = True
            if load_all_printer():
                printers = cache.get('badgeprint_printers')
            else:
                return {'status': 'no printer found'}
        printer = _select_cached_printer(printers, participant.event_id)
        if not printer:
            return {'status': 'no printer found'}
    print(f"printer = {printer}")
    data = {
        'code': participant.code,
        'participant': participant,
        'printer': printer,
        'event_name': participant.event.name,
        'first_name': participant.first_name,
        'last_name': participant.last_name,
        'company': participant.company,
        'label_size': printer['label'],
        'printer_uri': printer['uri'],
        'printer_model': 'QL-720NW',
        'orientation': 'rotated',
        'logo': participant.event.logo,
        'label_tpl': participant.event.label_tpl if participant.event.label_tpl else '',
        'ticket_type': participant.ticket_type,
        'debug': printer['debug'],
    }
    try:
        print_result = print_text(**data)
    except Exception as e:
        return {'status': f'label render exception: {e}'}

    if print_result is True:
        return {'status': 'ok'}
    return {'status': str(print_result)}

def load_all_printer():
    printers = Printer.objects.filter(active=True)
    serializer = PrinterSerializer(printers, many=True)
    if not printers:
        return False
    cache.set('badgeprint_printers', serializer.data, timeout=3600)
    return True

def print_raster_file_by_code(code, dry_print=False, force_regenerate=False):
    printer_reload = False
    printers = cache.get('badgeprint_printers')
    participant = _resolve_participant_by_identifier(code)
    event_id = participant.event_id if participant else None
    printer = None
    if not printers or force_regenerate:
        printer_reload = True
        if load_all_printer():
            printers = cache.get('badgeprint_printers')
    if printers:
        printer = _select_cached_printer(printers, event_id)
    elif dry_print:
        # Fallback virtual profile so preview can generate PNG/raster without hardware.
        printer = {
            'label': '62x29',
            'uri': 'file:///tmp/dry-print',
            'debug': True,
        }
    else:
        return {'status': 'no printer found.', 'printer_reload': printer_reload}

    if not printer:
        return {'status': 'no printer found.', 'printer_reload': printer_reload}

    artifacts = _media_artifact_paths(code, printer['label'])
    raster_file_path = artifacts['raster_file_path']
    if force_regenerate or not os.path.exists(raster_file_path):
        create_result = create_label(code, printer_override=printer)
        if create_result.get('status') not in ('ok',):
            return {
                'status': create_result.get('status', 'label generation failed'),
                'printer_reload': printer_reload,
                'dry_print': dry_print,
            }
    if os.path.exists(raster_file_path):
        if dry_print:
            status = 'dry_print_ready'
        else:
            status = send_raster_file_to_printer(printer['uri'], raster_file_path)
        result = {
            'status': status,
            'printer_reload': printer_reload,
            'dry_print': dry_print,
            'png_file_path': artifacts['png_file_path'],
            'raster_file_path': artifacts['raster_file_path'],
            'png_url': artifacts['png_url'],
            'raster_url': artifacts['raster_url'],
            'label': printer['label'],
            'artifact_version': time.time_ns(),
        }
    else:
        result = {
            'status': 'participant not exist',
            'printer_reload': printer_reload,
            'dry_print': dry_print,
        }
    return result

@csrf_exempt
@api_view(['PUT'])
def config_load_printers(request):
    if load_all_printer():
        return JsonResponse({'status': 'ok'})
    else:
        return JsonResponse({
            'status': 'error',
            'message': 'No printers found.'
        }, status=404)

@csrf_exempt
@api_view(['PUT'])
def print_raster_file(request):
    data = json.loads(request.body)
    code = data.get('code')
    dry_print = _is_truthy(data.get('dry_print'))
    service_metadata = {
        'code': code,
        'print_label': 1,
        'dry_print': dry_print,
        'force_regenerate': True,
    }
    service = Service(title='Badge Print', description=f'{code}', metadata=service_metadata)
    service.save()
    result = print_raster_file_by_code(
        code,
        dry_print=dry_print,
        force_regenerate=dry_print,
    )
    return JsonResponse(result)


@csrf_exempt
@api_view(['PUT'])
def print_raster_file_preview(request):
    data = json.loads(request.body)
    code = data.get('code')
    if not code:
        return JsonResponse({'status': 'missing code'}, status=400)

    service_metadata = {
        'code': code,
        'print_label': 1,
        'dry_print': True,
        'force_regenerate': True,
    }
    service = Service(title='Badge Print Preview', description=f'{code}', metadata=service_metadata)
    service.save()
    try:
        result = print_raster_file_by_code(code, dry_print=True, force_regenerate=True)
    except Exception as e:
        return JsonResponse({'status': f'preview exception: {e}'}, status=500)
    return JsonResponse(result)

@api_view(['PUT'])
def api_check_in(request):
    data = json.loads(request.body)
    code = data.get('code')
    print_label = data.get('print_label')
    dry_print = _is_truthy(data.get('dry_print'))

    if not code:
        return JsonResponse({'status': 'missing code'}, status=400)

    # First try code lookup regardless of current status so we can return
    # a friendly "already checked in" response for repeated scans.
    try:
        participant = Participant.objects.get(code=code)
    except Participant.DoesNotExist:
        participant = None

    if not participant:
        try:
            uuid.UUID(code)
            participant = Participant.objects.get(id=code)
        except ValueError:
            return JsonResponse({'status': 'non valid id'}, status=404)
        except Participant.DoesNotExist:
            return JsonResponse({'status': 'not found'}, status=404)

    if participant.status == Participant.STATUS_ATTENDED:
        return JsonResponse({
            'first_name': participant.first_name,
            'last_name': participant.last_name,
            'company': participant.company,
            'status': 'already_checked_in',
            'printer_reload': 0,
        })

    service_metadata = {
        'code': code,
        'print_label': print_label,
        'dry_print': dry_print,
        'participant_id': str(participant.id)
    }

    with transaction.atomic():
        participant.status = Participant.STATUS_ATTENDED
        participant.save()

        service = Service(title='Event Checkin', description=f'{code}', metadata=service_metadata)
        service.save()

        if print_label:
            service = Service(title='Badge Print', description=f'{code}', metadata=service_metadata)
            service.save()

    if print_label:
        status = print_raster_file_by_code(
            code,
            dry_print=dry_print,
            force_regenerate=dry_print,
        )
    else:
        status = {'status': 'success', 'printer_reload': 0}
    response = {
        'first_name': participant.first_name,
        'last_name': participant.last_name,
        'company': participant.company,
        'status': status['status'],
        'printer_reload': status['printer_reload'],
    }
    if print_label:
        response['dry_print'] = status.get('dry_print', False)
        response['png_url'] = status.get('png_url')
        response['png_file_path'] = status.get('png_file_path')
        response['raster_file_path'] = status.get('raster_file_path')
    return JsonResponse(response)

@api_view(['PUT'])
def api_check_out(request):
    data = json.loads(request.body)
    code = data.get('code')
    print_label = data.get('print_label')
    dry_print = _is_truthy(data.get('dry_print'))
    try:
        participant = Participant.objects.get(code=code, status=Participant.STATUS_ATTENDED)
    except Participant.DoesNotExist:
        participant = None
    if not participant:
        try:
            uuid.UUID(code)
            participant = Participant.objects.get(id=code, status=Participant.STATUS_ATTENDED)
        except ValueError:
            return JsonResponse({'status': 'non valid id'}, status=404)
        except Participant.DoesNotExist:
            return JsonResponse({'status': 'not found'}, status=404)
    service_metadata = {
        'code': code,
        'print_label': print_label,
        'dry_print': dry_print,
        'participant_id': str(participant.id)
    }

    with transaction.atomic():
        participant.status = Participant.STATUS_ATTENDING
        participant.save()

        service = Service(title='Event Checkout', description=f'{code}', metadata=service_metadata)
        service.save()

        if print_label:
            service = Service(title='Badge Print', description=f'{code}', metadata=service_metadata)
            service.save()

    if print_label:
        status = print_raster_file_by_code(
            code,
            dry_print=dry_print,
            force_regenerate=dry_print,
        )
    else:
        status = {'status': 'success', 'printer_reload': 0}
    response = {'status': status['status'], 'printer_reload': status['printer_reload']}
    if print_label:
        response['dry_print'] = status.get('dry_print', False)
        response['png_url'] = status.get('png_url')
        response['png_file_path'] = status.get('png_file_path')
        response['raster_file_path'] = status.get('raster_file_path')
    return JsonResponse(response)


def qrcode_checkin(request):
    return render(request, 'badgeprint/checkin.html')

@api_view(['GET'])
def api_scan_local_printers(request):
    ql = BrotherQLPrinter()
    results = ql.scan_printers()
    url = "https://sammy.hk/go/badgeprint/api/update_printers"
    url = "http://localhost:8000/badgeprint/api/update_printers"

    headers = {
        "Content-Type": "application/json",
    }
    try:
        # Make the PUT request with a 3-second timeout
        response = requests.put(url, data=json.dumps(data), headers=headers, timeout=3)

        # Check the response
        if response.status_code == 200:
            print("Success:", response.json())
        else:
            print(f"Error: {response.status_code} - {response.text}")

    except requests.exceptions.Timeout:
        print("Request timed out after 3 seconds")
    except requests.exceptions.RequestException as e:
        print(f"Request failed: {e}")

    return JsonResponse({'printers': results})

@api_view(['PUT'])
def api_update_printers(request):
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        requester_ip = x_forwarded_for.split(',')[0]
    else:
        requester_ip = request.META.get('REMOTE_ADDR')

    # Get the JSON data
    data = request.data
    printers = data.get('printers', [])

    if not isinstance(printers, list):
        return Response(
            {"error": "Printers must be an array"},
            status=status.HTTP_400_BAD_REQUEST
        )

    # Validate printer URLs
    for url in printers:
        if not isinstance(url, str) or not url.startswith('tcp://'):
            return Response(
                {"error": f"Invalid printer URL format: {url}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    try:
        # Get or create printer objects
        printer_objects = []
        for url in printers:
            printer, created = Printer.objects.get_or_create(
                ip=requester_ip,
                uri=url
            )
            if not created:
                # Update existing printer's IP if needed
                printer.added_by_ip = requester_ip
                printer.save()
            printer_objects.append(printer)

        # Serialize the response
        serializer = PrinterSerializer(printer_objects, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    except Exception as e:
        return Response(
            {"error": str(e)},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


def register(request):
    if request.method == 'POST':
        form = UserCreationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, 'Registration successful!')
            return redirect('community_list')
    else:
        form = UserCreationForm()
    return render(request, 'badgeprint/register.html', {'form': form})

def community_list(request):
    communities = Community.objects.filter(public=True, active=True)
    return render(request, 'badgeprint/community_list.html', {'communities': communities})

@login_required
def dashboard(request):
    owned_communities = Community.objects.filter(creator=request.user, active=True)
    admin_communities = Community.objects.filter(admins=request.user, active=True)
    member_communities = Community.objects.filter(members=request.user, active=True)
    return render(request, 'communities/dashboard.html', {
        'owned_communities': owned_communities,
        'admin_communities': admin_communities,
        'member_communities': member_communities
    })

@login_required
def create_community(request):
    if request.method == 'POST':
        form = CommunityForm(request.POST)
        if form.is_valid():
            community = form.save(commit=False)
            community.creator = request.user
            community.save()
            community.members.add(request.user)
            messages.success(request, 'Community created successfully!')
            return redirect('dashboard')
    else:
        form = CommunityForm()
    return render(request, 'communities/community_form.html', {'form': form, 'title': 'Create Community'})

@login_required
def update_community(request, community_id):
    community = get_object_or_404(Community, id=community_id, active=True)
    if request.user != community.creator and request.user not in community.admins.all():
        messages.error(request, 'You do not have permission to edit this community.')
        return redirect('dashboard')

    if request.method == 'POST':
        form = CommunityForm(request.POST, instance=community)
        if form.is_valid():
            form.save()
            messages.success(request, 'Community updated successfully!')
            return redirect('dashboard')
    else:
        form = CommunityForm(instance=community)
    return render(request, 'communities/community_form.html', {
        'form': form,
        'title': 'Update Community',
        'community': community
    })

@login_required
def deactivate_community(request, community_id):
    community = get_object_or_404(Community, id=community_id, creator=request.user)
    if request.method == 'POST':
        community.active = False
        community.save()
        messages.success(request, 'Community deactivated successfully!')
        return redirect('dashboard')
    return render(request, 'communities/deactivate_confirm.html', {'community': community})

def community_detail(request, community_id):
    community = get_object_or_404(Community, id=community_id, active=True)
    return render(request, 'communities/community_detail.html', {'community': community})

def participant_create_view(request, event_id):
    if request.method == 'POST':
        data = request.POST.copy()
        data['event'] = event_id
        serializer = ParticipantSerializer(data=data)
        if serializer.is_valid():
            serializer.save(id=uuid.uuid4(), active=True)
            messages.success(request, 'Participant created successfully.')
            return redirect('get_my_event', event_id=event_id)
        else:
            messages.error(request, 'Error creating participant.')
            return render(request, 'badgeprint/participant_form.html', {
                'errors': serializer.errors,
                'events': Event.objects.all(),
            })
    return render(request, 'badgeprint/participant_form.html', {'events': Event.objects.all()})

def participant_edit(request, participant_id):
    try:
        participant = Participant.objects.get(id=participant_id)
    except Participant.DoesNotExist:
        raise Http404("Participant not found")

    if request.method == 'POST':
        data = request.POST.copy()
        serializer = ParticipantSerializer(participant, data=data, partial=True)
        if serializer.is_valid():
            serializer.save()
            messages.success(request, 'Participant updated successfully.')
            return redirect('get_my_event', event_id=participant.event.id)

        messages.error(request, 'Error updating participant.')
        return render(request, 'badgeprint/participant_form.html', {
            'participant': participant,
            'events': Event.objects.all(),
            'errors': serializer.errors,
        })

    return render(request, 'badgeprint/participant_form.html', {
        'participant': participant,
        'events': Event.objects.all(),
    })

def list_my_participant(request):
    if request.method == 'POST':
        return redirect('list_my_event')
    return render(request, 'badgeprint/participant_form.html', {'events': Event.objects.all()})
